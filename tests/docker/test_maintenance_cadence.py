"""P6-T06 · Recurring maintenance cadence (RED first).

``setup.sh rotate-secrets`` exists but nothing schedules or documents it; the
P5-T01 key-escrow finding lives only in a checklist row. This contract locks:

- A ``make rotate-secrets`` target wired to the real ``setup.sh`` entrypoint.
- A "Recurring maintenance" section in BUILD_VERIFICATION.md stating the
  rotation cadence (quarterly) and the key-escrow duty after every backup.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MAKEFILE = (REPO / "Makefile").read_text(encoding="utf-8")
BUILD_DOC = (REPO / "BUILD_VERIFICATION.md").read_text(encoding="utf-8")


def test_makefile_rotate_secrets_target() -> None:
    assert re.search(r"^rotate-secrets:.*##", MAKEFILE, re.M), (
        "make rotate-secrets must exist with a help comment"
    )
    assert "setup.sh rotate-secrets" in MAKEFILE, (
        "the target must call the real setup.sh entrypoint"
    )


def test_phony_includes_rotate_secrets() -> None:
    phony = re.search(r"^\.PHONY:(.*)$", MAKEFILE, re.M)
    assert phony is not None and "rotate-secrets" in phony.group(1)


def test_build_doc_documents_rotation_cadence() -> None:
    assert re.search(r"Recurring maintenance", BUILD_DOC, re.I), (
        "BUILD_VERIFICATION.md must have a maintenance-cadence section"
    )
    assert re.search(r"quarterly", BUILD_DOC, re.I), "the rotation cadence must be stated"


def test_build_doc_carries_key_escrow_duty() -> None:
    assert re.search(r"key[- ]escrow", BUILD_DOC, re.I), (
        "the P5-T01 key-escrow duty must be restated where backups are documented"
    )
