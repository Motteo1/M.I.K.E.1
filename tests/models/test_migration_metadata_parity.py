"""P4-T06: migration ↔ metadata parity.

The migration chain must produce exactly the schema that ``Base.metadata``
declares — a drifted migration means a fresh deployment (migrations) and a
developer database (create_all / autogenerate) silently diverge.  These
tests statically cross-check the v1.0.0 migration against the live models.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect

from mike_common.db import (
    Base,
    models,  # noqa: F401 - registers all tables
)

REPO = Path(__file__).resolve().parents[2]
VERSIONS = REPO / "alembic" / "versions"
ALL_MIGRATIONS_SRC = "\n".join(
    p.read_text(encoding="utf-8") for p in sorted(VERSIONS.glob("*.py"))
)


def _upgrade_created_tables() -> set[str]:
    """Table names created by upgrade() across the whole migration chain."""
    tree = ast.parse(ALL_MIGRATIONS_SRC)
    tables: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "create_table"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                ):
                    tables.add(str(sub.args[0].value))
    return tables


def test_upgrade_creates_all_metadata_tables() -> None:
    created = _upgrade_created_tables()
    metadata = set(Base.metadata.tables)
    missing = metadata - created
    assert not missing, f"tables in metadata but not in upgrade(): {sorted(missing)}"
    extra = created - metadata
    assert not extra, f"tables created by upgrade() but not in metadata: {sorted(extra)}"


def test_upgrade_count_is_35() -> None:
    """34 v1.0.0 spec tables + scheduled_activity (P6-T08 second head)."""
    assert len(_upgrade_created_tables()) == 35


def test_downgrade_drops_every_upgrade_table() -> None:
    tree = ast.parse(ALL_MIGRATIONS_SRC)
    dropped: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "downgrade":
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "drop_table"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                ):
                    dropped.add(str(sub.args[0].value))
    created = _upgrade_created_tables()
    assert created == dropped, (
        f"asymmetric migration: created-not-dropped={created - dropped}, "
        f"dropped-not-created={dropped - created}"
    )


@pytest.mark.parametrize(
    "table", ["user", "audit_log", "approval_request", "knowledge_item", "usage_metric"]
)
def test_key_table_column_parity(table: str) -> None:
    """Spot-check: every metadata column of key tables is created in upgrade()."""
    created_cols: dict[str, set[str]] = {}
    tree = ast.parse(ALL_MIGRATIONS_SRC)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "upgrade":
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "create_table"
                    and sub.args
                    and isinstance(sub.args[0], ast.Constant)
                ):
                    name = str(sub.args[0].value)
                    cols = {
                        kw.value.func.id  # sa.Column(...)
                        for kw in sub.keywords
                        if kw.arg == "sa.Column"
                    } if False else set()
                    for stmt in sub.args[1:]:
                        if (
                            isinstance(stmt, ast.Call)
                            and isinstance(stmt.func, ast.Attribute)
                            and stmt.func.attr == "Column"
                            and stmt.args
                            and isinstance(stmt.args[0], ast.Constant)
                        ):
                            cols.add(str(stmt.args[0].value))
                    created_cols[name] = cols
    meta_cols = {c.name for c in Base.metadata.tables[table].columns}
    missing = meta_cols - created_cols[table]
    assert not missing, f"{table}: columns in metadata but not migrated: {missing}"


def test_migration_engine_roundtrip_matches_create_all(tmp_path: Path) -> None:
    """SQLite equivalence: migrate-only DB and create_all DB have identical
    table sets (column-level parity is dialect-dependent; full PG parity is
    the docker-marked harness's job)."""
    import os

    from alembic.config import Config

    from alembic import command

    mig_db = tmp_path / "mig.db"
    os.environ["ALEMBIC_DATABASE_URL"] = f"sqlite:///{mig_db}"
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    command.upgrade(cfg, "head")

    meta_db = tmp_path / "meta.db"
    engine = create_engine(f"sqlite:///{meta_db}")
    Base.metadata.create_all(engine)
    engine.dispose()

    insp_mig = inspect(create_engine(f"sqlite:///{mig_db}"))
    insp_meta = inspect(create_engine(f"sqlite:///{meta_db}"))
    mig_tables = {t for t in insp_mig.get_table_names() if t != "alembic_version"}
    meta_tables = set(insp_meta.get_table_names())
    assert mig_tables == meta_tables, (
        f"drift: migration-only={mig_tables - meta_tables}, "
        f"metadata-only={meta_tables - mig_tables}"
    )
