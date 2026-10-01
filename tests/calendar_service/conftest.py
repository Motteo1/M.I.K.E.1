"""Fixtures for reminder-delivery tests: file-backed SQLite + event seeder."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401  (registers tables)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.engine import Engine

_TEST_DB = ".pytest-reminders.db"


@pytest.fixture()
def engine() -> Iterator[Engine]:
    db_path = os.path.join(os.path.dirname(__file__), _TEST_DB)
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
def seed_event(engine: Engine) -> Any:
    """Insert a user + calendar account + event; return the inserted fields."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def _seed(
        *,
        start_minutes_ahead: int,
        reminder_minutes: list[int],
        status: str = "confirmed",
        title: str = "Dentist",
    ) -> dict[str, Any]:
        user_id = uuid.uuid4()
        account_id = uuid.uuid4()
        event_id = uuid.uuid4()
        start = datetime.now(UTC) + timedelta(minutes=start_minutes_ahead)
        with factory() as session:
            session.execute(
                Base.metadata.tables["user"].insert().values(
                    id=user_id,
                    username=f"user-{user_id.hex[:8]}",
                    password_hash="x" * 64,
                    totp_enabled=False,
                    role="user",
                )
            )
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
            session.execute(
                Base.metadata.tables["calendar_event"].insert().values(
                    id=event_id,
                    user_id=user_id,
                    account_id=account_id,
                    title=title,
                    start_time=start,
                    end_time=start + timedelta(minutes=30),
                    reminder_minutes=reminder_minutes,
                    status=status,
                    source="local",
                )
            )
            session.commit()
        return {"id": str(event_id), "user_id": str(user_id), "title": title}

    return _seed
