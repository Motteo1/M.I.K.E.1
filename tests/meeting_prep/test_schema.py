"""P7-T02 data contracts: `meeting_brief` table, migration chain, tier floor."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.approval.engine import DEFAULT_FLOOR_RULES
from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES

if TYPE_CHECKING:
    from collections.abc import Iterator


def test_meeting_brief_model_registered() -> None:
    names = {getattr(cls, "__tablename__", "") for cls in ALL_MODEL_CLASSES}
    assert "meeting_brief" in names
    table = Base.metadata.tables["meeting_brief"]
    assert {"id", "user_id", "event_id", "briefing_md", "briefing_json", "status"} <= set(
        table.c.keys()
    )


def test_brief_email_floor_rule_registered() -> None:
    assert "meeting_brief_email" in DEFAULT_FLOOR_RULES
    assert DEFAULT_FLOOR_RULES["meeting_brief_email"].min_tier == 1


def _revision_chain() -> dict[str, str | None]:
    chain: dict[str, str | None] = {}
    for path in Path("alembic/versions").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        values: dict[str, Any] = {}
        for node in tree.body:
            if (
                isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
                and node.target.id in {"revision", "down_revision"}
                and node.value is not None
            ):
                values[node.target.id] = ast.literal_eval(node.value)
        if "revision" in values:
            chain[values["revision"]] = values.get("down_revision")
    return chain


def test_migration_chains_from_triage_revision() -> None:
    chain = _revision_chain()
    assert "meeting_prep_01" in chain
    assert chain["meeting_prep_01"] == "triage_inbox_01"
    # Later Phase 7 agents may chain on top; head invariants live in
    # tests/models/test_migrations.py (single linear head).
    assert chain, "migration chain must be readable"


@pytest.fixture()
def _upgraded_db() -> Iterator[tuple[str, Any, Path]]:
    """Upgrade a throwaway SQLite file to head; yield (mig_url, cfg, path)."""
    import os

    from alembic.config import Config

    from alembic import command

    repo = Path(__file__).resolve().parents[2]
    mig_db = Path("meeting-prep.db")
    mig_db.unlink(missing_ok=True)
    os.environ["ALEMBIC_DATABASE_URL"] = f"sqlite:///{mig_db}"
    cfg = Config(str(repo / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo / "alembic"))
    command.upgrade(cfg, "head")
    try:
        yield f"sqlite:///{mig_db}", cfg, mig_db
    finally:
        mig_db.unlink(missing_ok=True)


def test_meeting_brief_table_exists_after_upgrade(
    _upgraded_db: tuple[str, Any, Path],
) -> None:
    from sqlalchemy import create_engine, inspect

    mig_url, _cfg, _p = _upgraded_db
    engine = create_engine(mig_url)
    try:
        assert "meeting_brief" in set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
