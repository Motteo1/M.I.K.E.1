"""Auto-scheduling worker tests (P6-T08 Phase C) — opt-in, default OFF."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401  (registers tables)
from services.calendar_service.auto_scheduler import auto_resolve_enabled, run_cycle

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from _pytest.monkeypatch import MonkeyPatch
    from sqlalchemy.engine import Engine

    SeedFn = Callable[..., None]


@pytest.fixture()
def engine() -> Iterator[Engine]:
    """Provide a fresh SQLite engine per test (file-backed)."""
    db_path = ".pytest-autosched.db"
    import os

    if os.path.exists(db_path):
        os.unlink(db_path)
    eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()
    if os.path.exists(db_path):
        os.unlink(db_path)


@pytest.fixture()
def user_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def seeded_engine(engine: Engine, user_id: uuid.UUID) -> SeedFn:
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _seed(*, activities: int = 1, events: int = 1) -> None:
        with factory() as session:
            session.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id,
                    username=f"auto-{user_id.hex[:8]}",
                    password_hash="x" * 64,
                    totp_enabled=False,
                    role="user",
                )
            )
            account_id = uuid.uuid4()
            session.execute(
                Base.metadata.tables["calendar_account"].insert().values(
                    id=account_id,
                    user_id=user_id,
                    provider="local",
                    account_label="Local",
                    calendar_id="primary",
                    active=True,
                    is_primary=True,
                )
            )
            now = datetime.now(UTC)
            for i in range(events):
                start = now + timedelta(days=1, hours=i * 2)
                session.execute(
                    Base.metadata.tables["calendar_event"].insert().values(
                        id=uuid.uuid4(),
                        user_id=user_id,
                        account_id=account_id,
                        title=f"Meeting {i}",
                        start_time=start,
                        end_time=start + timedelta(minutes=60),
                        reminder_minutes=[15, 60],
                        status="confirmed",
                        source="local",
                    )
                )
            for i in range(activities):
                start = now + timedelta(days=1, minutes=30 + i * 10)
                session.execute(
                    Base.metadata.tables["scheduled_activity"].insert().values(
                        id=uuid.uuid4(),
                        user_id=user_id,
                        title=f"Flexible task {i}",
                        desired_start=start,
                        desired_end=start + timedelta(minutes=30),
                        flexibility="flexible",
                        resolution_status="pending",
                        priority=2,
                        respect_quiet_hours=False,
                    )
                )
            session.commit()

    return _seed


def test_default_off(engine: Engine, seeded_engine: SeedFn) -> None:
    seeded_engine()
    assert auto_resolve_enabled() is False
    result = run_cycle(engine, now=datetime.now(UTC))
    assert result == {"enabled": False}, "Phase C must be inert without the env flag"


def test_enabled_resolves_pending(
    engine: Engine, seeded_engine: SeedFn, user_id: uuid.UUID, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("MIKE_SCHEDULE_AUTORESOLVE", "1")
    seeded_engine(activities=2)
    result = run_cycle(engine, now=datetime.now(UTC))
    assert result["enabled"] is True
    assert result["scheduled"] == 2, "both flexible activities get a slot"

    from sqlalchemy import select

    table = Base.metadata.tables["scheduled_activity"]
    with engine.connect() as conn:
        rows = conn.execute(select(table.c.resolution_status)).fetchall()
    assert all(r.resolution_status == "scheduled" for r in rows)


def test_enabled_no_busy_windows_still_schedules(
    engine: Engine, seeded_engine: SeedFn, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("MIKE_SCHEDULE_AUTORESOLVE", "1")
    seeded_engine(activities=1, events=0)
    result = run_cycle(engine, now=datetime.now(UTC))
    assert result["scheduled"] == 1


def test_fixed_activities_are_never_auto_moved(
    engine: Engine, seeded_engine: SeedFn, user_id: uuid.UUID, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setenv("MIKE_SCHEDULE_AUTORESOLVE", "1")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(UTC)
    with factory() as session:
        session.execute(
            Base.metadata.tables["scheduled_activity"].insert().values(
                id=uuid.uuid4(),
                user_id=user_id,
                title="Fixed anchor",
                desired_start=now + timedelta(hours=4),
                desired_end=now + timedelta(hours=4, minutes=30),
                flexibility="fixed",
                resolution_status="pending",
                priority=2,
                respect_quiet_hours=False,
            )
        )
        session.commit()
    run_cycle(engine, now=now)
    with factory() as session:
        row = session.execute(
            Base.metadata.tables["scheduled_activity"].select()
        ).fetchone()
    assert row is not None and row.resolution_status == "pending", (
        "fixed activities stay pending for explicit conflict handling"
    )
