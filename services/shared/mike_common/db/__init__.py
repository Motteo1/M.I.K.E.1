"""mike_common.db — SQLAlchemy models package for all 34 tables (P2-T02)."""

# Importing the models package registers every table on Base.metadata.
from mike_common.db import models as _models  # noqa: F401, PLC0415
from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.dialect import is_postgresql, is_sqlite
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
    "Base",
    "TimestampMixin",
    "UUIDPkMixin",
    "GUID",
    "INET",
    "JSONText",
    "BigSerialPk",
    "IntegerArray",
    "StringArray",
    "TIMESTAMPZ",
    "is_postgresql",
    "is_sqlite",
    "_models",
]
