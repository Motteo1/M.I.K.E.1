"""GO record + bootstrap script contract (RED first).

Locks two deliverables against the real record:

1. The Principal's GO on SIGNOFF_REQUEST.md / GREEN_LIGHT_CHECKLIST.md is
   recorded with date + signature role, while the daemon-gated checklist
   items 7-11 stay honestly marked (a GO on the sign-off request is not a
   claim that the live rehearsals ran).
2. ``scripts/bootstrap.sh`` — the one-command bring-up for a fresh Linux
   machine: installs system dependencies, the uv toolchain, the locked
   Python environment, validates, and (optionally) boots the stack —
   checking for errors at every step.
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - fixed-argv bash syntax check
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SIGNOFF = REPO / "SIGNOFF_REQUEST.md"
CHECKLIST = REPO / "GREEN_LIGHT_CHECKLIST.md"
BOOTSTRAP = REPO / "scripts" / "bootstrap.sh"
SIGNOFF_TEXT = SIGNOFF.read_text(encoding="utf-8")
CHECKLIST_TEXT = CHECKLIST.read_text(encoding="utf-8")
TEXT = BOOTSTRAP.read_text(encoding="utf-8") if BOOTSTRAP.is_file() else ""


# ── the GO record (honest) ───────────────────────────────────────────────────


def test_go_recorded_in_signoff() -> None:
    assert re.search(r"GO\s*—?\s*Phase 5 accepted", SIGNOFF_TEXT) or (
        re.search(r"\[x\].*GO", SIGNOFF_TEXT, re.I)
    ), "the GO must be recorded in the decision block"
    assert re.search(r"2026-09-27", SIGNOFF_TEXT), "decision date recorded"


def test_daemon_items_still_honest_after_go() -> None:
    """A GO on the sign-off must not fabricate the live rehearsals.

    Items 7-11 split by OBSERVED state (2026-10-21/25 daemon-host rehearsal
    round, recorded on the task board): a row with no live run yet stays ⏳
    and must cite the daemon-gated command it awaits; a row flipped ✅ must
    carry the live-rehearsal date that earned the flip (a verification date
    plus the recorded live evidence — drill exit 0, PG16 head, backup
    generation). A ✅ without a live date is fabrication.
    """
    rows = [line for line in CHECKLIST_TEXT.splitlines() if re.match(r"^\|\s*[7-9]\s*\|", line)]
    rows += [line for line in CHECKLIST_TEXT.splitlines() if re.match(r"^\|\s*1[01]\s*\|", line)]
    gated = (
        "make smoke",
        "make offline-drill",
        "setup.sh",
        "pytest -m docker",
        "make backup",
        "make restore",
    )
    for row in rows:
        if "⏳" in row:
            assert any(g in row for g in gated), (
                f"pending row must cite the gated command it awaits: {row[:80]}"
            )
        else:
            assert re.search(r"2026-10-2\d", row), (
                f"done row must carry its live-rehearsal date: {row[:80]}"
            )


def test_item14_go_without_fabricating_evidence() -> None:
    row14 = next(
        (ln for ln in CHECKLIST_TEXT.splitlines() if re.match(r"^\|\s*14\s*\|", ln)), ""
    )
    assert row14, "item 14 must exist"
    assert re.search(r"GO", row14), "item 14 must record the GO decision"
    assert "pending" in row14.lower(), (
        "item 14 must note items 7-11 remain pending live execution"
    )


# ── bootstrap script structure ───────────────────────────────────────────────


def test_bootstrap_exists_and_valid_bash() -> None:
    assert BOOTSTRAP.is_file(), "scripts/bootstrap.sh is the bring-up deliverable"
    result = subprocess.run(  # nosec B603, B607 - fixed argv, repo-local file
        [shutil.which("bash") or "bash", "-n", str(BOOTSTRAP)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"bash -n failed: {result.stderr}"


def test_strict_mode_and_error_handling() -> None:
    assert "set -euo pipefail" in TEXT, "strict mode"
    assert re.search(r"trap .*ERR|trap .*EXIT", TEXT), "error/exit trap for diagnostics"


def test_no_pipe_from_curl_to_shell() -> None:
    """Security: never 'curl ... | bash' the toolchain."""
    assert not re.search(r"curl[^\n|]*\|\s*(sudo\s+)?(ba)?sh", TEXT), (
        "no curl|bash — downloads then verify, or use the distro package"
    )


def test_prereq_checks_with_error_messages() -> None:
    """First-run error checking: missing prerequisites fail with guidance."""
    assert "command -v" in TEXT, "prerequisite presence checks"
    assert "apt-get" in TEXT or "dnf" in TEXT or "zypper" in TEXT, (
        "distro package installation for missing system deps"
    )
    assert "python3" in TEXT, "python3 provision path"


def test_installs_uv_and_locked_env() -> None:
    assert "uv" in TEXT, "uv toolchain install"
    assert "uv sync --frozen" in TEXT, "locked env install (--frozen is the contract)"
    assert re.search(r"--extra (dev|docker)|--all-extras", TEXT)


def test_python_is_venv_first() -> None:
    assert ".venv/bin/python" in TEXT or "VIRTUAL_ENV" in TEXT, (
        "the script must run project python through the venv, not bare python"
    )


def test_validation_and_stack_steps() -> None:
    """First-run error checking: validate import, tests, then optional stack."""
    assert "import mike_common" in TEXT or "-c \"import" in TEXT, "import validation step"
    assert "pytest" in TEXT, "smoke test step"
    assert re.search(r"--check|check_only|CHECK_ONLY|dry-run|DRY_RUN", TEXT), (
        "a no-mutation verification mode must exist"
    )
    assert "make smoke" in TEXT, "optional stack bring-up step"


def test_docker_optional_with_clear_skip() -> None:
    assert re.search(r"docker", TEXT, re.I)
    assert re.search(r"SKIP_DOCKER|with_docker|WITH_DOCKER|docker_optional", TEXT, re.I), (
        "the script must run without docker (documented skip)"
    )


def test_root_guard() -> None:
    assert re.search(r"EUID|id -u", TEXT), "root usage must be guarded/advised"


def test_makefile_bootstrap_target() -> None:
    makefile = (REPO / "Makefile").read_text(encoding="utf-8")
    assert re.search(r"^bootstrap:.*##", makefile, re.M), "Makefile bootstrap target"
    assert "scripts/bootstrap.sh" in makefile


def test_no_secret_literals() -> None:
    assert "CHANGE_ME" not in TEXT or "password" not in TEXT.lower()
    assert not re.search(r"sk-[A-Za-z0-9]{20}", TEXT)
