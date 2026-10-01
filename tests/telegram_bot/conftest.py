"""DB fixtures for telegram_bot tests (P6-T02 reminder outbox)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401  (registers tables)

if TYPE_CHECKING:
    from collections.abc import Iterator

_TEST_DB = ".pytest-telegram.db"


@pytest.fixture()
def db_session() -> Iterator[Session]:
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
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        eng.dispose()
        if os.path.exists(db_path):
            os.unlink(db_path)
