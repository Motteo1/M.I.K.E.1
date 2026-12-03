"""P7-T04 data contracts: `journal_entry`, migration chain, tier floor."""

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


def test_journal_entry_model_registered() -> None:
    names = {getattr(cls, "__tablename__", "") for cls in ALL_MODEL_CLASSES}
    assert "journal_entry" in names
    table = Base.metadata.tables["journal_entry"]
    assert {
        "id",
        "user_id",
        "period",
        "period_start",
        "period_end",
        "content_md",
        "sentiment",
        "cited_metrics",
        "approval_id",
    } <= set(table.c.keys())


def test_journal_save_floor_rule_registered() -> None:
    assert "journal_save" in DEFAULT_FLOOR_RULES
    assert DEFAULT_FLOOR_RULES["journal_save"].min_tier == 1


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


def test_migration_chains_from_kb_curation_revision() -> None:
    chain = _revision_chain()
    assert "journal_entry_01" in chain
    assert chain["journal_entry_01"] == "kb_curation_01"


@pytest.fixture()
def _upgraded_db() -> Iterator[tuple[str, Any, Path]]:
    import os

    from alembic.config import Config

    from alembic import command

    repo = Path(__file__).resolve().parents[2]
    mig_db = Path("journal-entry.db")
    mig_db.unlink(missing_ok=True)
    os.environ["ALEMBIC_DATABASE_URL"] = f"sqlite:///{mig_db}"
    cfg = Config(str(repo / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo / "alembic"))
    command.upgrade(cfg, "head")
    try:
        yield f"sqlite:///{mig_db}", cfg, mig_db
    finally:
        mig_db.unlink(missing_ok=True)


def test_journal_entry_exists_after_upgrade(_upgraded_db: tuple[str, Any, Path]) -> None:
    from sqlalchemy import create_engine, inspect

    mig_url, _cfg, _p = _upgraded_db
    engine = create_engine(mig_url)
    try:
        assert "journal_entry" in set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
