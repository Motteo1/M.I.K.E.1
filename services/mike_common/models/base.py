"""SQLAlchemy 2.0 declarative base, mixins, and portable custom types."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
)

# ── Portable custom types ────────────────────────────────────────────────────

class GUID:
    """Portable UUID type: native PG UUID on PostgreSQL, CHAR(32) on SQLite."""

    impl = String(32)
    cache_ok = True

    def bind_processor(self, dialect):
        if dialect.name == "postgresql":
            return None  # native UUID
        def process(value: uuid.UUID | None) -> str | None:
            return value.hex if value is not None else None
        return process

    def result_processor(self, dialect):
        if dialect.name == "postgresql":
            return None
        def process(value: str | None) -> uuid.UUID | None:
            return uuid.UUID(value) if value is not None else None
        return process

    def column_expression(self, col):
        return col

    def bind_expression(self, bindvalue):
        return bindvalue

    def dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return PG_UUID(as_uuid=True).dialect_impl(dialect)
        return self.impl(dialect)


class StringArray:
    """Portable TEXT[] type: native PG array on PostgreSQL, JSON string on SQLite."""

    impl = Text
    cache_ok = True

    def bind_processor(self, dialect):
        if dialect.name == "postgresql":
            return None
        import json
        def process(value: list[str] | None) -> str | None:
            return json.dumps(value) if value is not None else None
        return process

    def result_processor(self, dialect):
        if dialect.name == "postgresql":
            return None
        import json
        def process(value: str | None) -> list[str]:
            if value is None:
                return []
            try:
                return json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return []
        return process

    def column_expression(self, col):
        return col

    def bind_expression(self, bindvalue):
        return bindvalue

    def dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return JSONB().dialect_impl(dialect)
        return self.impl(dialect)


class JSONBPortable:
    """Portable JSONB type: native JSONB on PostgreSQL, JSON string on SQLite."""

    impl = Text
    cache_ok = True

    def bind_processor(self, dialect):
        if dialect.name == "postgresql":
            return None
        import json
        def process(value: dict | list | None) -> str | None:
            return json.dumps(value) if value is not None else None
        return process

    def result_processor(self, dialect):
        if dialect.name == "postgresql":
            return None
        import json
        def process(value: str | None) -> dict | list | None:
            if value is None:
                return None
            try:
                return json.loads(value)
            except (json.JSONDecodeError, TypeError):
                return None
        return process

    def column_expression(self, col):
        return col

    def bind_expression(self, bindvalue):
        return bindvalue

    def dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return JSONB().dialect_impl(dialect)
        return self.impl(dialect)


class InetPortable:
    """Portable INET type: native INET on PostgreSQL, VARCHAR on SQLite."""

    impl = String(45)
    cache_ok = True

    def column_expression(self, col):
        return col

    def bind_expression(self, bindvalue):
        return bindvalue

    def dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return INET().dialect_impl(dialect)
        return self.impl(dialect)


class BigIntPortable:
    """Portable BIGSERIAL: native BIGSERIAL on PostgreSQL, INTEGER on SQLite."""

    impl = None  # Set per-dialect

    def column_expression(self, col):
        return col

    def bind_expression(self, bindvalue):
        return bindvalue

    def dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import BIGSERIAL
            return BIGSERIAL().dialect_impl(dialect)
        from sqlalchemy import BigInteger
        return BigInteger().dialect_impl(dialect)


def generate_uuid() -> uuid.UUID:
    """Generate a new UUID4."""
    return uuid.uuid4()


def utcnow() -> datetime:
    """Return current UTC time with timezone."""
    return datetime.now(UTC)


# ── Declarative base ─────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    """Base class for all ORM models."""
    pass


# ── Mixins ────────────────────────────────────────────────────────────────────

class UUIDPrimaryKeyMixin:
    """Adds UUID primary key column."""

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        primary_key=True,
        default=generate_uuid,
    )


class TimestampMixin:
    """Adds created_at and updated_at columns."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class UUIDPrimaryKeyTimestampMixin(UUIDPrimaryKeyMixin, TimestampMixin):
    """Combined UUID PK + timestamps — used by most tables."""
    pass
