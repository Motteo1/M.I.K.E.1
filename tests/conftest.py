"""Root pytest fixtures: file-backed SQLite engine/session per test.

SQLite provides the fast unit-test harness (full schema round-trip); real
PostgreSQL behaviour is covered by the Docker harness in tests/models/conftest.py
(marker ``docker``).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

# Force dialect detection to SQLite for the unit harness, regardless of the
# ambient environment (DATABASE_URL may point at real PG in dev).
os.environ["DATABASE_URL"] = "sqlite:///./.pytest-mike.db"

from mike_common.db import Base  # noqa: E402
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: E402, F401

TEST_DB_FILE = Path("./.pytest-mike.db")


def _fresh_engine() -> Engine:
    if TEST_DB_FILE.exists():
        TEST_DB_FILE.unlink()
    engine = create_engine(
        f"sqlite:///{TEST_DB_FILE}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


@pytest.fixture()
def engine() -> Iterator[Engine]:
    eng = _fresh_engine()
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()
    if TEST_DB_FILE.exists():
        TEST_DB_FILE.unlink()


@pytest.fixture()
def dbsession(engine: Engine) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        # Tests commit explicitly when persistence matters; teardown rolls back
        # so intentionally-failed transactions never poison the next test.
        session.rollback()
        session.close()


@pytest.fixture()
def user_id() -> uuid.UUID:
    return uuid.uuid4()
