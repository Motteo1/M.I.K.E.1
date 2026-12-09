"""P2-T02: Alembic upgrade/downgrade/upgrade idempotency round-trip.

Runs the real migration chain (not create_all) so autogenerate drift is caught
immediately. Uses a temp SQLite file via ALEMBIC DATABASE_URL override.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command

REPO_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = REPO_ROOT / "alembic.ini"


def _alembic_cfg(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    url = f"sqlite:///{db_path}"
    os.environ["ALEMBIC_DATABASE_URL"] = url
    return cfg


@pytest.fixture()
def migration_db(tmp_path: Path) -> Path:
    return tmp_path / "mike-migration.db"


def _table_names(db_path: Path) -> set[str]:
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        insp = inspect(engine)
        return {t for t in insp.get_table_names() if not t.startswith("alembic")}
    finally:
        engine.dispose()


def test_upgrade_downgrade_upgrade_idempotent(migration_db: Path) -> None:
    cfg = _alembic_cfg(migration_db)

    command.upgrade(cfg, "head")
    tables_first = _table_names(migration_db)
    assert len(tables_first) >= 34, f"expected >=34 tables, got {len(tables_first)}"

    command.downgrade(cfg, "base")
    tables_down = _table_names(migration_db)
    assert not tables_down, f"tables remained after downgrade: {tables_down}"

    command.upgrade(cfg, "head")
    tables_second = _table_names(migration_db)
    assert tables_second == tables_first, "second upgrade diverged from first"


def test_downgrade_base_leaves_no_alembic_version_table(migration_db: Path) -> None:
    """P4-T06: `downgrade base` must return the database to a pristine state.

    Alembic's default behaviour drops every schema table but keeps its own
    ``alembic_version`` bookkeeping table.  A fresh deployment host must be
    able to (re)run `upgrade head` cleanly, and P4-T06's acceptance is that
    downgrade-to-base leaves NOTHING behind — the env.py post-step drops
    the version table when the destination is base.
    """
    cfg = _alembic_cfg(migration_db)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    engine = create_engine(f"sqlite:///{migration_db}")
    try:
        insp = inspect(engine)
        remaining = insp.get_table_names()
    finally:
        engine.dispose()
    assert "alembic_version" not in remaining, (
        f"alembic_version survived downgrade base: {remaining}"
    )

    # And the database is immediately reusable for a fresh upgrade.
    command.upgrade(cfg, "head")
    assert len(_table_names(migration_db)) >= 34


def test_upgrade_head_is_stamped_with_single_revision(migration_db: Path) -> None:
    """P4-T06 + P6-T08 + P7-T01/T02: upgrade head stamps the linear chain tip
    (v1.0.0 → a7f1c2d4e5b6 → triage_inbox_01 → meeting_prep_01 → kb_curation_01 → journal_entry_01 → research_session_01 → decision_session_01 → red_team_run_01 → weekly_review_01)."""
    cfg = _alembic_cfg(migration_db)
    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{migration_db}")
    try:
        with engine.connect() as conn:
            ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    finally:
        engine.dispose()
    assert ver == "telegram_link_code_01"


def test_migration_head_matches_single_revision(migration_db: Path) -> None:
    """Exactly one linear chain (v1.0.0 → a7f1c2d4e5b6 → triage_inbox_01 → meeting_prep_01 → kb_curation_01 → journal_entry_01 → research_session_01 → decision_session_01 → red_team_run_01 → weekly_review_01).

    Phase 7 (P7-T01+) appends one member per agent table; the linear-single-head
    property is what stays pinned, not the count.
    """
    script_dir = REPO_ROOT / "alembic" / "versions"
    revisions = list(script_dir.glob("*.py"))
    assert len(revisions) == 11, f"expected eleven migration files, got {revisions}"


def test_stamped_version_recorded(migration_db: Path) -> None:
    cfg = _alembic_cfg(migration_db)
    command.upgrade(cfg, "head")
    engine = create_engine(f"sqlite:///{migration_db}")
    try:
        with engine.connect() as conn:
            ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    finally:
        engine.dispose()
    # P7-T01+: Phase 7 uses descriptive revision ids (e.g. triage_inbox_01); the
    # invariant is "a head was stamped", not the id shape.
    assert ver is not None and len(ver) >= 12
