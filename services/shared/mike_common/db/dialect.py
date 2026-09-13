"""Dialect detection helpers for dialect-guarded model features."""

from __future__ import annotations

import os


def is_postgresql() -> bool:
    """True when the DATABASE_URL targets PostgreSQL (production default)."""
    url = os.environ.get("DATABASE_URL", "postgresql://localhost/mike")
    return url.startswith(("postgresql", "postgres"))


def is_sqlite() -> bool:
    """True when the DATABASE_URL targets SQLite (unit-test harness)."""
    url = os.environ.get("DATABASE_URL", "postgresql://localhost/mike")
    return url.startswith("sqlite")


__all__ = ["is_postgresql", "is_sqlite"]
