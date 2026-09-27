"""P5-T06 · Sign-off request contract (structural, RED first).

Locks ``SIGNOFF_REQUEST.md`` — the formal Phase 5 presentation to the
Principal — to the real record:

- It must present P5-T01..T05 and pin the reviewed commit.
- It must defer go/no-go to GREEN_LIGHT_CHECKLIST and must NOT fabricate a
  decision (the decision block ships blank with explicit options).
- It must honestly state the daemon-gated precondition (checklist items
  7-11) before item 14 can be ticked.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "SIGNOFF_REQUEST.md"
TEXT = DOC.read_text(encoding="utf-8") if DOC.is_file() else ""


# ── existence / sanity ───────────────────────────────────────────────────────


def test_signoff_request_exists() -> None:
    assert DOC.is_file(), "SIGNOFF_REQUEST.md is the P5-T06 deliverable"


def test_code_fences_balanced() -> None:
    assert TEXT.count("```") % 2 == 0, "unclosed code fence"


# ── presentation completeness ────────────────────────────────────────────────


def test_all_phase5_tasks_presented() -> None:
    for task in ("P5-T01", "P5-T02", "P5-T03", "P5-T04", "P5-T05"):
        assert task in TEXT, f"{task} must be presented"


def test_reviewed_commit_pinned() -> None:
    assert re.search(r"ca515ca|f37883d", TEXT), (
        "the sign-off request must pin the reviewed commit"
    )


def test_evidence_docs_referenced() -> None:
    for doc in (
        "HANDOVER.md",
        "GREEN_LIGHT_CHECKLIST.md",
        "ROLLBACK.md",
        "TASK_BOARD.md",
    ):
        assert doc in TEXT, f"{doc} must be referenced as evidence"


# ── honesty: no fabricated decision, precondition stated ────────────────────


def test_decision_block_ships_blank() -> None:
    """The decision is the Principal's: the block must offer the options
    without a pre-marked outcome."""
    assert re.search(r"GO|NO-GO", TEXT), "decision options must be offered"
    assert not re.search(r"decision\s*[:=]\s*GO", TEXT, re.I), (
        "the decision must not be pre-filled"
    )
    assert re.search(r"Sign(ed)?.*(name|date)|signature", TEXT, re.I), (
        "a signature/date block must be present for the Principal"
    )


def test_daemon_precondition_stated() -> None:
    """Items 7-11 on a Docker host gate checklist item 14."""
    for gated in ("make smoke", "make offline-drill", "pytest -m docker"):
        assert gated in TEXT, f"the daemon-gated {gated} must be named"
    assert re.search(r"items?\s+7[-\u2013]11", TEXT), (
        "the 7-11 precondition must be explicit"
    )


def test_defers_go_no_go_to_checklist() -> None:
    assert "GREEN_LIGHT_CHECKLIST" in TEXT
    assert "item 14" in TEXT or "item 14".title() in TEXT


def test_in_sandbox_status_honest() -> None:
    assert re.search(r"1,702|1702", TEXT), "current suite count cited"
    assert "P5-T06" in TEXT
