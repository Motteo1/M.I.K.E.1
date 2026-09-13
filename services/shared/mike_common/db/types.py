"""Dialect-aware column types and PostgreSQL-only guard helpers.

PostgreSQL-native types (UUID, INET, JSONB, TEXT[], BIGSERIAL, timestamptz)
degrade to portable equivalents on SQLite so the full schema round-trips in
the unit-test harness (TASK_BOARD P2-T02 acceptance) while real deployments
keep native types.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, cast

from sqlalchemy import DateTime, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import INET, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.types import TypeDecorator, TypeEngine

# --- Platform-native types (unwrapped on PG) ---------------------------------


class GUID(TypeDecorator[Any]):
    """UUID: native UUID on PostgreSQL, CHAR(32) hex elsewhere.

    Non-PG binds are normalised to canonical 32-char hex so that column
    defaults (applied below the type layer, where the sqlite3 driver adapts
    raw UUIDs to hex) and attribute-bound foreign keys always agree.
    """

    impl = String(32)
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return cast("TypeEngine[Any]", dialect.type_descriptor(PG_UUID(as_uuid=True)))
        return cast("TypeEngine[Any]", dialect.type_descriptor(String(32)))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        if dialect.name == "postgresql":
            return uuid.UUID(value) if isinstance(value, str) else value
        return uuid.UUID(str(value)).hex

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        if isinstance(value, str):
            return uuid.UUID(value)
        return value


class JSONText(TypeDecorator[Any]):
    """JSONB on PostgreSQL, TEXT-wrapped JSON on other dialects."""

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return cast("TypeEngine[Any]", dialect.type_descriptor(JSONB()))
        return cast("TypeEngine[Any]", dialect.type_descriptor(Text()))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return json.dumps(value) if not isinstance(value, str) else value

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return json.loads(value) if isinstance(value, str) else value


class TIMESTAMPZ(TypeDecorator[Any]):
    """Timezone-aware timestamp: TIMESTAMPTZ on PG, TIMESTAMP on SQLite."""

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return cast("TypeEngine[Any]", dialect.type_descriptor(DateTime(timezone=True)))
        return cast("TypeEngine[Any]", dialect.type_descriptor(DateTime(timezone=False)))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return value

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        return value


class NetworkAddress(TypeDecorator[Any]):
    """INET on PostgreSQL; VARCHAR(64) elsewhere (IPs/CIDRs as text)."""

    impl = String(64)
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return cast("TypeEngine[Any]", dialect.type_descriptor(INET()))
        return cast("TypeEngine[Any]", dialect.type_descriptor(String(64)))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return value

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        return value


# --- Portable array types ------------------------------------------------------


class StringArray(TypeDecorator[Any]):
    """TEXT[] on PostgreSQL; JSON-encoded list of strings elsewhere."""

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import ARRAY  # noqa: PLC0415

            return cast("TypeEngine[Any]", dialect.type_descriptor(ARRAY(Text())))
        return cast("TypeEngine[Any]", dialect.type_descriptor(Text()))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return json.dumps(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return json.loads(value)


class IntegerArray(TypeDecorator[Any]):
    """INTEGER[] on PostgreSQL; JSON-encoded list of ints elsewhere."""

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import ARRAY  # noqa: PLC0415

            return cast("TypeEngine[Any]", dialect.type_descriptor(ARRAY(Integer())))
        return cast("TypeEngine[Any]", dialect.type_descriptor(Text()))

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return json.dumps(value)

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return json.loads(value)


# --- BIGSERIAL surrogate for high-volume tables -------------------------------


def BigSerialPk() -> Any:
    """BIGSERIAL primary key on PostgreSQL (BigInteger PK renders BIGSERIAL);
    INTEGER autoincrement elsewhere."""
    from sqlalchemy import BigInteger  # noqa: PLC0415

    return BigInteger().with_variant(Integer(), "sqlite")


# --- Server defaults for text[] columns ---------------------------------------

EMPTY_ARRAY_DEFAULT = text("'{}'")


def with_empty_array_default(column_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Attach server_default '{}' for TEXT[] columns (PG-only, dialect-guarded)."""
    from mike_common.db.dialect import is_postgresql  # noqa: PLC0415

    if is_postgresql():
        column_kwargs["server_default"] = EMPTY_ARRAY_DEFAULT
    return column_kwargs


__all__ = [
    "GUID",
    "JSONText",
    "TIMESTAMPZ",
    "NetworkAddress",
    "StringArray",
    "IntegerArray",
    "BigSerialPk",
    "INET",
    "EMPTY_ARRAY_DEFAULT",
    "with_empty_array_default",
]
