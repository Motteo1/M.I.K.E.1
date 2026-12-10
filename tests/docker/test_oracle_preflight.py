"""Oracle preflight contract (structural — no daemon and no OCI tenancy).

Locks ``scripts/oci_preflight.sh`` to ``ORACLE_DEPLOY.md``: the host shape the
runbook asks for, the secret list taken from the compose file, and the honest
exit-code contract. The script itself reads the host; here we lock what it
must look at.
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404 - fixed-argv bash syntax check
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO / "scripts" / "oci_preflight.sh"
SCRIPT = SCRIPT_PATH.read_text(encoding="utf-8") if SCRIPT_PATH.is_file() else ""
RUNBOOK = (REPO / "ORACLE_DEPLOY.md").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT


def test_preflight_script_exists_and_is_executable() -> None:
    assert SCRIPT_PATH.is_file(), "scripts/oci_preflight.sh is the runbook's gate"
    assert os.access(SCRIPT_PATH, os.X_OK), "the runbook calls it as bash scripts/oci_preflight.sh"


def test_preflight_bash_syntax_valid() -> None:
    result = subprocess.run(  # nosec B603, B607 - fixed argv, repo-local file
        [shutil.which("bash") or "bash", "-n", str(SCRIPT_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_preflight_checks_the_runbook_host_shape(script: str) -> None:
    assert "x86_64" in script, "the chosen shape is the x86 E5.Flex"
    assert ">= 4" in script or "-ge 4" in script, "runbook asks for at least 4 OCPUs"
    assert "23000" in script, "the runbook plan is 24 GB of RAM"
    assert "80" in script, "images and model weights need about 80 GB of free disk"


def test_preflight_reads_secrets_from_compose(script: str) -> None:
    assert "docker-compose.yml" in script
    assert "docker/secrets" in script
    assert "600" in script, "§4.8: every secret file is mode 0600"


def test_preflight_renders_compose_and_checks_the_public_port(script: str) -> None:
    assert "docker compose" in script and "config -q" in script
    assert "8443" in script, "the only public app port behind the load balancer"


def test_preflight_reports_ready_or_not_ready(script: str) -> None:
    assert "READY: no blocking problem found" in script
    assert "NOT READY:" in script
    assert "exit 1" in script, "a FAIL must fail the check"


def test_runbook_invokes_the_preflight_before_the_build() -> None:
    assert "bash scripts/oci_preflight.sh" in RUNBOOK
    assert RUNBOOK.index("bash scripts/oci_preflight.sh") < RUNBOOK.index("bash scripts/smoke.sh")
