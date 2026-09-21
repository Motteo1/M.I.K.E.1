"""Alembic environment for Project Mike.

Reads ALEMBIC_DATABASE_URL (falls back to DATABASE_URL), imports the full
model metadata, and enables batch mode for SQLite round-trip tests.
"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mike_common.db import Base  # noqa: E402
from mike_common.db import models  # noqa: E402, F401  (registers all tables)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

url = (
    os.environ.get("ALEMBIC_DATABASE_URL")
    or os.environ.get("DATABASE_URL")
    or "sqlite:///./alembic-dev.db"
)
config.set_main_option("sqlalchemy.url", url)

target_metadata = Base.metadata


def _is_sqlite() -> bool:
    return url.startswith("sqlite")


def run_migrations_offline() -> None:
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=_is_sqlite(),
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            render_as_batch=_is_sqlite(),
        )
        with context.begin_transaction():
            context.run_migrations()

        # P4-T06: `downgrade base` must return the database to a pristine
        # state. Alembic deletes its version stamp AFTER the revision's
        # downgrade() runs, so the cleanup happens here — on the same
        # connection, after run_migrations() — when the downgrade target is
        # base.  `upgrade head` recreates and re-stamps the table.
        # (alembic's get_revision_argument() returns None for a `base`
        # destination — see alembic/runtime/environment.py — and its
        # get_starting_revision_argument() is only for ranged "a:b" targets.)
        downgrade_to_base = context.get_revision_argument() is None
        if downgrade_to_base:
            from sqlalchemy import text

            connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
