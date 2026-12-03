"""P5-T05 · HANDOVER.md contract (structural, RED first).

Locks the handover release package to the actual Phase 5 record:

- All four completed Phase 5 tasks (P5-T01..T04) summarized with their real
  evidence (suite counts, artifacts).
- The package inventory lists only things that exist in the repo.
- The two scope-named files that were never shipped (SECURITY_POLICY,
  TELEGRAM_SETUP) must be accounted for honestly, not claimed as artifacts.
- Known issues found-and-fixed during Phase 5 are recorded.
- Verification status is honest: sandbox-green vs daemon-gated pending,
  deferring to GREEN_LIGHT_CHECKLIST for the go/no-go.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "HANDOVER.md"
TEXT = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""

GATED_COMMANDS = (
    "make smoke",
    "make offline-drill",
    "setup.sh",
    "pytest -m docker",
    "make backup",
)


# ── existence / sanity ───────────────────────────────────────────────────────


def test_handover_doc_exists() -> None:
    assert DOC.is_file(), "HANDOVER.md is the P5-T05 deliverable"


def test_code_fences_balanced() -> None:
    assert TEXT.count("```") % 2 == 0, "unclosed code fence"


# ── Phase 5 task coverage ────────────────────────────────────────────────────


def test_all_four_completed_tasks_summarized() -> None:
    for task in ("P5-T01", "P5-T02", "P5-T03", "P5-T04"):
        assert task in TEXT, f"{task} must be summarized in the handover"


def test_p5t01_evidence_cited() -> None:
    """P5-T01's fresh-clone re-verification numbers and caught regression."""
    assert re.search(r"1,694|1694", TEXT), "P5-T01 clone suite count must be cited"
    assert "secrets-scan" in TEXT, "the caught secrets-scan regression must be recorded"


def test_p5t02_evidence_cited() -> None:
    assert re.search(r"1,702|1702", TEXT), "current suite count must be cited"
    assert "offline_drill" in TEXT or "offline-drill" in TEXT
    assert "knowledge_bank/api.py" in TEXT, "the fixed KB auth defect file must be named"


def test_p5t03_p5t04_artifacts_cited() -> None:
    assert "ROLLBACK.md" in TEXT and "GREEN_LIGHT_CHECKLIST.md" in TEXT
    assert "test_rollback_doc.py" in TEXT and "test_green_light_checklist.py" in TEXT


def test_new_artifacts_exist_in_repo() -> None:
    """Every artifact the package claims to ship must exist."""
    for artifact in (
        "scripts/offline_drill.sh",
        "tests/e2e/test_p5t02_offline_drill.py",
        "tests/db/test_engine_factory.py",
        "services/shared/mike_common/db/engine.py",
        "ROLLBACK.md",
        "GREEN_LIGHT_CHECKLIST.md",
    ):
        assert (REPO / artifact).is_file(), f"{artifact} missing but cited"
        assert artifact in TEXT, f"{artifact} must be listed in the handover"


# ── package inventory ────────────────────────────────────────────────────────


def test_package_inventory_covers_board_scope() -> None:
    """The board scope: code, compose, env.example, setup.sh, n8n JSONs, docs."""
    for item in ("docker-compose.yml", "env.example", "setup.sh", "n8n"):
        assert item in TEXT, f"package inventory must include {item}"


def test_workflow_count_is_accurate() -> None:
    """P7-T01/T02 added the first Phase 7 agent triggers (14 workflows now)."""
    workflows = list((REPO / "docker" / "n8n" / "workflows").glob("*.json"))
    assert len(workflows) == 14
    assert re.search(r"\b14\b.*workflow|workflow.*\b14\b", TEXT, re.I), (
        "the handover must cite the real 14-workflow count"
    )


def test_unshipped_scope_files_accounted_honestly() -> None:
    """SECURITY_POLICY / TELEGRAM_SETUP were named in scope but never created."""
    assert "SECURITY_POLICY" in TEXT, "must address the unshipped scope item"
    assert "TELEGRAM_SETUP" in TEXT
    for name in ("SECURITY_POLICY", "TELEGRAM_SETUP"):
        assert not re.search(rf"{name}\.md.*✅|✅.*{name}\.md", TEXT), (
            f"{name} must not be claimed as a shipped artifact"
        )


# ── known issues + honest verification status ───────────────────────────────


def test_known_issues_recorded() -> None:
    assert re.search(r"Known issues|Found and fixed|Defects", TEXT, re.I)
    assert "ServiceTokenMinter" in TEXT or "401" in TEXT, (
        "the KB auth defect must be in the known-issues record"
    )
    assert re.search(r"escrow", TEXT, re.I), "the key-escrow finding must be recorded"


def test_verification_status_honest() -> None:
    gated_rows = [line for line in TEXT.splitlines() if any(g in line for g in GATED_COMMANDS)]
    assert gated_rows, "daemon-gated commands must appear in the verification section"
    assert re.search(r"GREEN_LIGHT_CHECKLIST", TEXT), (
        "go/no-go must defer to the checklist"
    )
    assert not re.search(r"make smoke.*(passed|✅|green)", TEXT, re.I), (
        "the live smoke must not be claimed as passed"
    )


def test_points_to_p5t06_signoff() -> None:
    assert "P5-T06" in TEXT and re.search(r"Principal|sign-off", TEXT, re.I)


def test_release_commit_pinned() -> None:
    """The package must pin the commit it was assembled from (dfe1e67 = the
    P5-T03+P5-T04 work on top of the merged P5-T02 state)."""
    assert re.search(r"dfe1e67|77b59c9", TEXT), (
        "the handover must pin the release commit"
    )
