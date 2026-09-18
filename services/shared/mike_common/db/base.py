"""SQLAlchemy declarative base, naming convention, and shared column mixins.

All tables (P2-T02) derive from :class:`Base`. UUID primary keys and
timezone-aware timestamps are applied via :class:`UUIDPkMixin` and
:class:`TimestampMixin` per ARCHITECTURE.md section 2 ("All tables use UUID
primary keys, created_at/updated_at timestamps..."); the two high-volume
tables ``usage_metric`` and ``trace_log`` use BIGSERIAL per their spec.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Index,
    MetaData,
    SmallInteger,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from mike_common.db.types import TIMESTAMPZ

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base with a stable naming convention for Alembic autogen."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    def to_dict(self) -> dict[str, Any]:
        """Serialise column values into a plain dict (test/debug helper)."""
        return {
            c.key: getattr(self, c.key)
            for c in self.__table__.columns
        }


class UUIDPkMixin:
    """UUID primary key with a Python-side default (portable across dialects)."""

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


class TimestampMixin:
    """created_at/updated_at with DB-side defaults; updated_at bumped on UPDATE."""

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMPZ,
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMPZ,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


__all__ = [
    "NAMING_CONVENTION",
    "Base",
    "BigInteger",
    "CheckConstraint",
    "Index",
    "SmallInteger",
    "TimestampMixin",
    "UUIDPkMixin",
]
