"""P7-T01 schema/migration contracts for the Inbox Triage Agent (tests-first).

Locks the Phase 7 additions to the real machinery:

- the new alembic revision chains from ``a7f1c2d4e5b6`` (the P6-T08 head) and
  the migration chain keeps a single linear head;
- ``inbox_message`` gains ``triage_label`` / ``triaged_at`` exactly as §8.1 of
  ARCHITECTURE.md specifies;
- the ``triage_batch`` VIEW exists after ``upgrade head``, hides batches with
  no ``inbox_triage%`` approval_request rows, and is dropped by ``downgrade``;
- the §4.3 floor rules for the two new action types are registered.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.approval.engine import DEFAULT_FLOOR_RULES
from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[2]
VERSIONS = REPO / "alembic" / "versions"


def _revisions() -> dict[str, str | None]:
    """Map every migration's revision id to its down_revision."""
    out: dict[str, str | None] = {}
    for path in sorted(VERSIONS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rev: str | None = None
        down: str | None = None
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id == "revision" and isinstance(node.value, ast.Constant):
                    rev = str(node.value.value)
                if node.target.id == "down_revision" and isinstance(node.value, ast.Constant):
                    down = str(node.value.value) if node.value.value is not None else None
        if rev is not None:
            out[rev] = down
    return out


# ── Migration chain ──────────────────────────────────────────────────────────


def test_inbox_triage_revision_chains_from_p6_head() -> None:
    """Exactly one Phase 7 revision, chained from the a7f1c2d4e5b6 head."""
    chain = _revisions()
    child = [
        rev
        for rev, down in chain.items()
        if down == "a7f1c2d4e5b6" and "triage" in rev
    ]
    assert len(child) == 1, f"expected one triage revision from a7f1c2d4e5b6, got {child}"


def test_migration_chain_has_a_single_head() -> None:
    """Linear history: exactly one revision that is nobody's down_revision."""
    chain = _revisions()
    parents = {down for down in chain.values() if down is not None}
    heads = [rev for rev in chain if rev not in parents]
    assert len(heads) == 1, f"expected one alembic head, got {sorted(heads)}"


# ── Metadata columns (§8.1) ─────────────────────────────────────────────────


def test_inbox_message_gains_triage_columns() -> None:
    inbox = Base.metadata.tables["inbox_message"]
    for col in ("triage_label", "triaged_at"):
        assert col in inbox.c, f"inbox_message.{col} missing from metadata"
    label = inbox.c.triage_label
    assert label.nullable is True
    assert str(label.type) == "VARCHAR(32)", f"triage_label type drifted: {label.type}"
    assert inbox.c.triaged_at.nullable is True


# ── Alembic lifecycle of the triage_batch view ──────────────────────────────


@pytest.fixture()
def _upgraded_db() -> Iterator[tuple[str, Any, Path]]:
    """Upgrade a throwaway SQLite file to head; yield (mig_url, meta_url, cfg)."""
    from alembic.config import Config

    from alembic import command

    mig_db = Path("triage-view.db")
    if mig_db.exists():
        mig_db.unlink()
    os.environ["ALEMBIC_DATABASE_URL"] = f"sqlite:///{mig_db}"
    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    command.upgrade(cfg, "head")
    config_obj = cfg
    try:
        yield f"sqlite:///{mig_db}", config_obj, mig_db
    finally:
        if mig_db.exists():
            mig_db.unlink()


def test_triage_batch_view_exists_after_upgrade(_upgraded_db: tuple[str, Any, Path]) -> None:
    from sqlalchemy import create_engine, inspect, text

    mig_url, _cfg, _p = _upgraded_db
    engine = create_engine(mig_url, connect_args={"check_same_thread": False})
    try:
        views = set(inspect(engine).get_view_names())
        assert "triage_batch" in views

        batch_id = "11111111-1111-1111-1111-111111111111"
        user_id = "22222222-2222-2222-2222-222222222222"
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO user (id, username, password_hash, role, "
                    "auto_allow_paths, auto_allow_email_domains) "
                    "VALUES (:u, 'u', 'h', 'user', '[]', '[]')"
                ),
                {"u": user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO approval_batch (id, user_id, title, max_tier, size, status) "
                    "VALUES (:id, :u, 'Inbox triage — 1 proposal', 1, 1, 'pending')"
                ),
                {"id": batch_id, "u": user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO approval_request (id, requester, batch_id, actor_service, "
                    "action_type, summary, diff, risk_level, risk_score, urgency_score, "
                    "scope_score, tier, tier_reasoning, context_profile, expires_at, status) "
                    "VALUES (:id, :u, :b, 'test', 'inbox_triage', 's', '{}', 'low', 0.2, 0.2, "
                    "0.1, 1, 'profile', 'default_generic', '2027-10-27 00:00:00', 'pending')"
                ),
                {"id": "33333333-3333-3333-3333-333333333333", "u": user_id, "b": batch_id},
            )
        with engine.connect() as conn:
            seen = conn.execute(
                text("SELECT id FROM triage_batch")
            ).fetchall()
        assert [r[0] for r in seen] == [batch_id]
    finally:
        engine.dispose()


def test_view_hidden_for_non_triage_batches(_upgraded_db: tuple[str, Any, Path]) -> None:
    from sqlalchemy import create_engine, text

    mig_url, _cfg, _p = _upgraded_db
    engine = create_engine(mig_url, connect_args={"check_same_thread": False})
    try:
        batch_id = "44444444-4444-4444-4444-444444444444"
        user_id = "55555555-5555-5555-5555-555555555555"
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO user (id, username, password_hash, role, "
                    "auto_allow_paths, auto_allow_email_domains) "
                    "VALUES (:u, 'u2', 'h', 'user', '[]', '[]')"
                ),
                {"u": user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO approval_batch (id, user_id, title, max_tier, size, status) "
                    "VALUES (:id, :u, 'Regular send batch', 1, 1, 'pending')"
                ),
                {"id": batch_id, "u": user_id},
            )
            conn.execute(
                text(
                    "INSERT INTO approval_request (id, requester, batch_id, actor_service, "
                    "action_type, summary, diff, risk_level, risk_score, urgency_score, "
                    "scope_score, tier, tier_reasoning, context_profile, expires_at, status) "
                    "VALUES (:id, :u, :b, 'test', 'send_email_whitelist', 's', '{}', 'low', "
                    "0.2, 0.2, 0.1, 1, 'profile', 'email_send_trusted', "
                    "'2027-10-27 00:00:00', 'pending')"
                ),
                {"id": "66666666-6666-6666-6666-666666666666", "u": user_id, "b": batch_id},
            )
        with engine.connect() as conn:
            seen = conn.execute(text("SELECT id FROM triage_batch")).fetchall()
        assert batch_id not in {r[0] for r in seen}
    finally:
        engine.dispose()


def test_view_downgrade_reversible(_upgraded_db: tuple[str, Any, Path]) -> None:
    from sqlalchemy import create_engine, inspect

    from alembic import command

    mig_url, cfg, _p = _upgraded_db
    command.downgrade(cfg, "a7f1c2d4e5b6")
    engine = create_engine(mig_url, connect_args={"check_same_thread": False})
    try:
        assert "triage_batch" not in set(inspect(engine).get_view_names())
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
    engine = create_engine(mig_url, connect_args={"check_same_thread": False})
    try:
        assert "triage_batch" in set(inspect(engine).get_view_names())
    finally:
        engine.dispose()


# ── §4.3 floor rules ────────────────────────────────────────────────────────


def test_phase7_floor_rules_registered() -> None:
    assert "inbox_triage" in DEFAULT_FLOOR_RULES
    assert DEFAULT_FLOOR_RULES["inbox_triage"].min_tier == 1
    assert "inbox_triage_destructive" in DEFAULT_FLOOR_RULES
    assert DEFAULT_FLOOR_RULES["inbox_triage_destructive"].min_tier == 2


def test_floor_rules_are_enforced_by_the_engine() -> None:
    from mike_common.approval.engine import ApprovalEngine

    eng = ApprovalEngine()
    assert eng.evaluate("inbox_triage", 0.01, 0.01, 0.01).tier >= 1
    assert eng.evaluate("inbox_triage_destructive", 0.01, 0.01, 0.01).tier == 2
