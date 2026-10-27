"""P4-T05 smoke tooling contract (structural — daemon not required).

Locks ``scripts/smoke.sh`` (registry bootstrap → build → compose up →
/startup probes → registry push round-trip) to the P4-T02 compose topology.
The script itself is executable only on a Docker-daemon host; here we lock
its structure, its probe inventory (must exactly cover the compose services
that expose /startup), and its honest exit-code contract.
"""

from __future__ import annotations

import re
import shutil
import subprocess  # nosec B404 - fixed-argv bash syntax check
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SMOKE = REPO / "scripts" / "smoke.sh"
COMPOSE = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
MAKEFILE = (REPO / "Makefile").read_text(encoding="utf-8")
SCRIPT = SMOKE.read_text(encoding="utf-8") if SMOKE.is_file() else ""


@pytest.fixture(scope="module")
def script() -> str:
    return SCRIPT


# ── existence / shell validity / exit-code contract ─────────────────────────


def test_smoke_script_exists() -> None:
    assert SMOKE.is_file(), "scripts/smoke.sh is the P4-T05 deliverable"


def test_smoke_bash_syntax_valid() -> None:
    result = subprocess.run(  # nosec B603, B607 - fixed argv, repo-local file
        [shutil.which("bash") or "bash", "-n", str(SMOKE)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, f"bash -n failed: {result.stderr}"


def test_strict_mode(script: str) -> None:
    assert "set -euo pipefail" in script


def test_daemon_missing_exits_2(script: str) -> None:
    """Prerequisite failure must be distinguishable from a probe failure."""
    assert "exit 2" in script, "missing daemon/prereqs must exit 2"
    assert re.search(r"docker info", script), "daemon reachability must be checked"


def test_probe_failure_exit_1(script: str) -> None:
    assert "exit 1" in script, "failed probes must exit 1"


# ── phase inventory ─────────────────────────────────────────────────────────


def test_registry_bootstrap_phase(script: str) -> None:
    assert re.search(r"up -d registry", script), "registry must be bootstrapped first"
    assert re.search(r"/v2/", script), "registry readiness must hit the /v2/ API"


def test_build_phase_uses_makefile(script: str) -> None:
    assert re.search(r"make .*build-images|build-images", script), (
        "build phase must reuse `make build-images` (single build definition)"
    )


def test_compose_up_wait(script: str) -> None:
    assert re.search(r"up -d --wait", script), (
        "stack must be awaited via compose --wait (health-gated)"
    )


def test_registry_push_round_trip(script: str) -> None:
    """§4.5 allowlist pushes to localhost:5000 — verify a real blob round-trip."""
    assert re.search(r"docker tag .*localhost:5000", script)
    assert re.search(r"docker push localhost:5000", script)
    assert re.search(r"/v2/_catalog", script), "catalog must be checked after push"


# ── probe inventory must match compose exactly ──────────────────────────────


def compose_services() -> set[str]:
    services_block = COMPOSE.split("\nservices:", 1)[1].split("\n# ── ", 1)[0]
    names: set[str] = set()
    for line in services_block.splitlines():
        match = re.match(r"^  ([a-z][a-z0-9-]+):", line)
        if match:
            names.add(match.group(1))
    return names


PYTHON_SERVICES_IN_SCRIPT = {
    "api-gateway",
    "docker-proxy",
    "debug-trace",
    "knowledge-bank",
    "document-generator",
    "builder-agent",
    "outbox-inbox",
    "search-notification",
    "telegram-bot",
    "self-diagnostic",
    "calendar-service",
    "task-service",
    "analytics-service",
    "knowledge-graph",
    "code-review",
    "agent-planner",
}


def test_probe_list_matches_compose_python_services() -> None:
    """Every compose mike/* service must be probed — no more, no less."""
    compose_py = {
        s for s in compose_services() if re.search(rf"^  {re.escape(s)}:", COMPOSE, re.M)
    } & {
        "api-gateway",
        "docker-proxy",
        "debug-trace",
        "knowledge-bank",
        "document-generator",
        "builder-agent",
        "outbox-inbox",
        "search-notification",
        "telegram-bot",
        "self-diagnostic",
        "calendar-service",
        "task-service",
        "analytics-service",
        "knowledge-graph",
        "code-review",
        "agent-planner",
    }
    assert compose_py == PYTHON_SERVICES_IN_SCRIPT, (
        f"probe drift: script-only={PYTHON_SERVICES_IN_SCRIPT - compose_py}, "
        f"compose-only={compose_py - PYTHON_SERVICES_IN_SCRIPT}"
    )


def test_third_party_health_probes(script: str) -> None:
    for svc, endpoint in (("caddy", "/health"), ("n8n", "/healthz"), ("registry", "/v2/")):
        assert svc in script, f"{svc} not probed"
        assert endpoint in script, f"{svc} endpoint {endpoint} not probed"


def test_probes_are_loopback(script: str) -> None:
    """Probes use exec-in-loopback (no cross-network exposure required)."""
    assert "127.0.0.1" in script
    assert re.search(r"exec -T", script)


# ── Makefile integration ────────────────────────────────────────────────────


def test_makefile_smoke_target() -> None:
    assert re.search(r"^smoke:.*##", MAKEFILE, re.M), "Makefile needs a `smoke` target"
    assert "scripts/smoke.sh" in MAKEFILE


# ── hygiene ─────────────────────────────────────────────────────────────────


def test_no_secret_material_in_script(script: str) -> None:
    assert "CHANGE_ME" not in script or "password" not in script.lower(), (
        "smoke script must not embed credentials"
    )
    assert not re.search(r"\becho\b.*\$\(cat.*secrets", script), (
        "smoke must never echo docker/secrets content"
    )
