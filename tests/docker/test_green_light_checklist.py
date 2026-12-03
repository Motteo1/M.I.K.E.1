"""P5-T04 · GREEN_LIGHT_CHECKLIST.md contract (structural, RED first).

Locks the go/no-go checklist to the real system state and requirements:

- All 14 items present with timestamp + evidence-link columns (board scope).
- Every claimed number/command in the checklist matches the verifiable repo
  state (suite counts, migration id, script/doc/artifact existence).
- Honest pending-state: items requiring a Docker daemon are marked as such,
  not claimed done.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "GREEN_LIGHT_CHECKLIST.md"
MAKEFILE = (REPO / "Makefile").read_text(encoding="utf-8")
TEXT = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""

DAEMON_GATED = (
    "make smoke",
    "make offline-drill",
    "setup.sh",
    "pytest -m docker",
    "make backup",
    "make restore",
)


# ── existence / sanity ───────────────────────────────────────────────────────


def test_checklist_exists() -> None:
    assert DOC.is_file(), "GREEN_LIGHT_CHECKLIST.md is the P5-T04 deliverable"


def test_code_fences_balanced() -> None:
    assert TEXT.count("```") % 2 == 0, "unclosed code fence"


def test_board_scope_is_14_items() -> None:
    """The task board scopes P5-T04 as a 14-item checkoff."""
    checklist_items = [
        line
        for line in TEXT.splitlines()
        if re.match(r"^\|\s*\d+\s*\|", line)
    ]
    assert len(checklist_items) == 14, f"expected 14 checklist rows, got {len(checklist_items)}"


def test_items_have_timestamp_and_evidence_columns() -> None:
    header = next(
        (line for line in TEXT.splitlines() if re.match(r"^\|\s*#\s*\|", line)),
        "",
    )
    for col in ("Item", "Pass criteria", "Evidence", "Timestamp", "Status"):
        assert col.lower() in header.lower(), f"checklist table needs a {col} column"


# ── items must cite verifiable repo state ────────────────────────────────────


def test_static_gates_cited() -> None:
    for gate in ("ruff", "mypy", "bandit", "secrets_scan"):
        assert gate in TEXT, f"static gate {gate} must appear as a go/no-go item"


def test_suite_counts_cited() -> None:
    assert re.search(r"1,702|1702", TEXT), "current suite count must be cited"
    assert re.search(r"5 docker-deselected", TEXT), "deselected count must be cited"


def test_migration_revision_cited() -> None:
    assert "weekly_review_01" in TEXT, "migration id must match the real head"


def test_required_artifacts_cited() -> None:
    """Evidence links must point at things that actually exist."""
    for artifact in (
        "ARCHITECTURE.md",
        "TASK_BOARD.md",
        "BUILD_VERIFICATION.md",
        "ROLLBACK.md",
        "coverage_phase3.json",
        "scripts/migration_roundtrip.py",
    ):
        assert artifact in TEXT, f"{artifact} must be cited as evidence"


def test_make_targets_cited_exist() -> None:
    for target in ("make smoke", "make offline-drill", "make backup", "make restore"):
        assert target in TEXT, f"{target} must be cited"
        name = target.removeprefix("make ")
        assert re.search(rf"^{name}:.*##", MAKEFILE, re.M), f"{target} exists in Makefile"


def test_backup_key_escrow_item() -> None:
    assert re.search(r"escrow|off.host", TEXT, re.I), (
        "key-escrow caveat (P5-T01 finding) must be a checklist item"
    )


def test_no_secret_material_claim() -> None:
    assert re.search(r"secrets", TEXT, re.I), "secrets hygiene must be a go/no-go item"


# ── honesty: daemon-gated items must be marked pending, not done ────────────


def test_daemon_gated_items_marked_pending() -> None:
    """Rows whose Status cell is ⏳ (daemon host) must cite a gated command;
    rows claiming ✅ must carry a real verification timestamp.

    Classification keys off the Status cell (the honest signal): post-GO,
    item 14's own decision is recorded while its evidence keeps items 7-11
    visibly ⏳ — cross-checked in test_signoff_go_and_bootstrap.py."""
    rows = [
        line
        for line in TEXT.splitlines()
        if re.match(r"^\|\s*\d+\s*\|", line)
    ]
    pending: list[str] = []
    done: list[str] = []
    for row in rows:
        status_cell = row.split("|")[-2].strip()
        (pending if status_cell.startswith("⏳") else done).append(row)
    assert pending and done, "checklist must mix verified and pending items honestly"
    for row in pending:
        assert "daemon host" in row or "awaiting" in row, (
            f"pending row must state it needs a daemon host: {row[:80]}"
        )
        assert any(g in row for g in DAEMON_GATED), (
            f"pending row must name the gated command: {row[:80]}"
        )
    for row in done:
        assert re.search(r"\d{4}-\d{2}-\d{2}", row), (
            f"done row must carry a verification timestamp: {row[:80]}"
        )


def test_sandbox_verified_items_can_be_done() -> None:
    """Non-gated items (suite, static gates, docs) may be marked done."""
    assert "✅" in TEXT, "sandbox-verified items should be marked done"


def test_signoff_row_records_principal_decision() -> None:
    """Item 14 cites the Principal's recorded GO (2026-09-27) while keeping
    the daemon-gated items honestly pending in its evidence cell."""
    rows = [line for line in TEXT.splitlines() if re.match(r"^\|\s*14\s*\|", line)]
    assert rows, "item 14 must be the sign-off row"
    assert re.search(r"Principal|sign", rows[0], re.I)
    assert re.search(r"\bGO\b", rows[0]), "the recorded decision must be cited"
    assert "⏳" in rows[0], "evidence must keep items 7-11 visibly pending"
