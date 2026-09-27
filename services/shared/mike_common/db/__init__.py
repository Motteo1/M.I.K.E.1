"""mike_common.db — SQLAlchemy models package for all 34 tables (P2-T02)."""

# Importing the models package registers every table on Base.metadata.
from mike_common.db import models as _models
from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.dialect import is_postgresql, is_sqlite
from mike_common.db.engine import (
    DEFAULT_PG_CONNECT_TIMEOUT_S,
    DEFAULT_POOL_RECYCLE_S,
    DEFAULT_SQLITE_BUSY_TIMEOUT_S,
    HardenedEngineError,
    create_hardened_engine,
)
from mike_common.db.types import (
    GUID,
    INET,
    TIMESTAMPZ,
    BigSerialPk,
    IntegerArray,
    JSONText,
    StringArray,
)

__all__ = [
    "DEFAULT_PG_CONNECT_TIMEOUT_S",
    "DEFAULT_POOL_RECYCLE_S",
    "DEFAULT_SQLITE_BUSY_TIMEOUT_S",
    "GUID",
    "INET",
    "TIMESTAMPZ",
    "Base",
    "BigSerialPk",
    "HardenedEngineError",
    "IntegerArray",
    "JSONText",
    "StringArray",
    "TimestampMixin",
    "UUIDPkMixin",
    "_models",
    "create_hardened_engine",
    "is_postgresql",
    "is_sqlite",
]
