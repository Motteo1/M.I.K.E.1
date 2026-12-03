"""P5-T03 · Rollback procedures doc contract (structural, per repo convention).

Locks ``ROLLBACK.md`` to the real rollback machinery so the doc cannot drift
from what the system actually does:

- Tool deploy rollback: compose stop/remove + revert commit + alembic
  downgrade (the task-board scope), grounded in the real seams
  (``registered_tool``/``builder_job`` rows, localhost:5000-only registry).
- KB change rollback: KB git revert with the real commit-message format,
  archive-not-rm reversibility, and one-time approval-token idempotency
  (replay is refused — a new approval is required).
- Restore interop: ``make backup`` / ``make restore GEN=<ts>`` and the
  restore.sh honest exit-code contract (4 = verification failure,
  5 = Tier-3 gate), plus post-rollback verification via ``make smoke``.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "ROLLBACK.md"
MAKEFILE = (REPO / "Makefile").read_text(encoding="utf-8")
RESTORE = (REPO / "scripts" / "restore.sh").read_text(encoding="utf-8")
TEXT = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""


# ── existence / sanity ───────────────────────────────────────────────────────


def test_rollback_doc_exists() -> None:
    assert DOC.is_file(), "ROLLBACK.md is the P5-T03 deliverable"


def test_code_fences_balanced() -> None:
    assert TEXT.count("```") % 2 == 0, "unclosed code fence"


# ── tool-deploy rollback (task-board scope) ──────────────────────────────────


def test_tool_deploy_stop_and_revert() -> None:
    # Real mechanism: the §4.5 proxy allowlist's approval-gated stop op.
    assert "stop-container" in TEXT, "the proxy stop-container op must be documented"
    assert "docker.stop-container" in TEXT, "the stop is audited (§4.7)"
    assert re.search(r"alembic downgrade", TEXT), "alembic downgrade must be documented"
    assert re.search(r"git revert", TEXT, re.I), "commit revert must be documented"


def test_downgrade_targets_the_real_revision() -> None:
    """The doc must name the actual previous revision, not a placeholder."""
    assert "red_team_run_01" in TEXT, "downgrade target must be revision red_team_run_01"
    # And that id must be a real revision in alembic/versions/.
    versions = list((REPO / "alembic" / "versions").glob("*.py"))
    assert any("red_team_run_01" in p.read_text(encoding="utf-8") for p in versions)


def test_tool_registry_seams_named() -> None:
    """The tool rollback section must reference the real persistence seams."""
    assert "registered_tool" in TEXT
    assert "deploy_approval_id" in TEXT
    assert "localhost:5000" in TEXT, "tool images are registry-local by §4.5"


# ── KB change rollback ───────────────────────────────────────────────────────


def test_kb_git_revert_with_real_commit_format() -> None:
    assert re.search(r"git revert|git -C .*revert|Revert", TEXT), (
        "KB section must document a git revert of the approval commit"
    )
    assert "Approval:" in TEXT, "must reference the real commit-message format"


def test_tool_stop_is_approval_gated() -> None:
    """Stopping tool containers consumes a one-time token (delete_tool → T3)."""
    assert "approval_token" in TEXT
    assert re.search(r"delete_tool", TEXT)


def test_kb_archive_never_rm() -> None:
    assert re.search(r"archive", TEXT, re.I), "KB deletes are archive moves (§4.6)"
    assert not re.search(r"rm -rf\s+/(mike/data/knowledge|kb)", TEXT), (
        "the doc must never instruct rm -rf on the KB tree"
    )


def test_kb_approval_token_idempotency() -> None:
    """Replay of a consumed one-time token must be documented as refused."""
    assert re.search(r"single-use|one-time|replay", TEXT, re.I)
    assert re.search(r"new approval", TEXT, re.I), (
        "idempotency rule: re-applying requires a fresh approval"
    )


# ── restore / backup interop + verification ─────────────────────────────────


def test_backup_before_rollback_rule() -> None:
    assert re.search(r"make backup", TEXT), "every rollback starts with a backup"


def test_restore_exit_codes_match_restore_sh() -> None:
    """The doc's exit-code claims must match scripts/restore.sh exactly."""
    for code, meaning in ((4, "verification failure"), (5, "Tier 3")):
        assert re.search(rf"\b{code}\b.*{meaning}|{meaning}.*\b{code}\b", TEXT, re.I), (
            f"exit {code} ({meaning}) must be documented as restore.sh defines it"
        )
    # Ground truth from the script header.
    assert "4 verification failure" in RESTORE
    assert "5 needs Tier 3" in RESTORE
    assert re.search(r"make restore", TEXT)


def test_post_rollback_verification_via_smoke() -> None:
    assert re.search(r"make smoke", TEXT), "rollbacks end with a smoke verification"


def test_audit_log_referenced() -> None:
    assert "audit_log" in TEXT, "rollback steps must be auditable/audited"


def test_makefile_backup_restore_targets_exist() -> None:
    """The procedures must only reference targets that exist."""
    assert re.search(r"^backup:.*##", MAKEFILE, re.M)
    assert re.search(r"^restore:.*##", MAKEFILE, re.M)
    assert "scripts/offline_drill.sh" not in TEXT.split("## ")[1]  # sanity: doc, not drill
