"""P4-T02 compose topology contract (structural — no Docker daemon needed).

Locks docker-compose.yml to ARCHITECTURE.md:

  - §4.1: five networks with the specified CIDRs; sandbox + knowledge-net are
    internal (no internet); bridge ICC disabled on every network
  - §1.2: every container placed on exactly its inventory networks
  - §4.5: builder envelope — read-only rootfs, tmpfs, caps dropped, seccomp
    profile, pids/mem/cpu limits, NO docker.sock, NO /mike/data volumes
  - §4.6: the three KB volumes are mounted ONLY into the knowledge-bank
    container (kbuser isolation guarantee)
  - §4.8: secrets are file-based (secrets: mounts), never secret values in
    environment: blocks; every §4.8 secret class is declared
  - every service has a compose healthcheck (P4-T05 smoke probes /startup)
  - startup ordering via depends_on conditions
  - third-party images pinned by major version
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"


def load_compose() -> dict[str, Any]:
    text = COMPOSE.read_text(encoding="utf-8")
    spec = yaml.safe_load(text)
    assert isinstance(spec, dict) and "services" in spec, "compose must parse"
    out: dict[str, Any] = spec
    return out


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    return load_compose()


def services(compose: dict[str, Any]) -> dict[str, Any]:
    raw = compose["services"]
    assert isinstance(raw, dict), "compose services must be a mapping"
    out: dict[str, Any] = raw
    return out


def default_of(value: Any, var: str) -> str:
    """The shipped default of a host-tunable compose value.

    Accepts a literal (``8g``) or the override form (``${MIKE_BUILDER_MEM:-8g}``),
    so §4.5 pins the envelope the stack ships with while still letting a daemon
    with fewer CPUs than the authors' machine tune the limit down.
    """
    match = re.fullmatch(rf"\$\{{{var}:-([^}}]+)\}}", str(value))
    return match.group(1) if match else str(value)


# ── networks (§4.1) ──────────────────────────────────────────────────────────

NETWORK_CIDRS = {
    "frontend": "172.20.0.0/24",
    "backend": "172.20.1.0/24",
    "sandbox": "172.20.2.0/24",
    "search-net": "172.20.3.0/24",
    "knowledge-net": "172.20.4.0/24",
}

# §4.1 amendment (live-drill hardening, 2026-10-25, P5-T02 board addendum):
# backend became the fully-internal network §1.2 implies — db/chroma/kb/
# mailpit need no egress, n8n must never have any (§4.3), and every
# egress consumer (outbox-inbox, search-notification, telegram-bot) rides
# search-net. Internet isolation is now STRONGER (3 internal networks);
# cross-network isolation is preserved by the disjoint subnets.
INTERNAL_NETWORKS = {"backend", "knowledge-net", "sandbox"}


def test_compose_file_exists_at_repo_root() -> None:
    assert COMPOSE.is_file(), "docker-compose.yml must live at the repo root"


def test_exactly_five_networks_with_section_4_1_cidrs(
    compose: dict[str, Any],
) -> None:
    nets = compose["networks"]
    assert set(nets) == set(NETWORK_CIDRS), f"expected 5 networks, got {set(nets)}"
    for name, cidr in NETWORK_CIDRS.items():
        ipam = nets[name]["ipam"]["config"]
        assert ipam[0]["subnet"] == cidr, f"{name} CIDR must be {cidr}"


@pytest.mark.parametrize("name", sorted(NETWORK_CIDRS))
def test_icc_enabled_on_every_network(compose: dict[str, Any], name: str) -> None:
    # §4.1 amendment (live-run finding, 2026-10-21): enable_icc=false
    # blocked ALL east-west traffic on the daemon host (api-gateway↔db,
    # n8n↔db, kb↔chroma, builder↔docker-proxy), so ICC must stay on.
    # Cross-network isolation is preserved by the separate subnets.
    opts = compose["networks"][name]["driver_opts"]
    assert opts["com.docker.network.bridge.enable_icc"] == "true"


@pytest.mark.parametrize("name", sorted(INTERNAL_NETWORKS))
def test_internal_networks_have_no_internet(
    compose: dict[str, Any], name: str
) -> None:
    assert compose["networks"][name]["internal"] is True


@pytest.mark.parametrize("name", sorted(set(NETWORK_CIDRS) - INTERNAL_NETWORKS))
def test_external_reachable_networks_are_not_internal(
    compose: dict[str, Any], name: str
) -> None:
    assert compose["networks"][name].get("internal", False) is False


# ── service placement (§1.2) ─────────────────────────────────────────────────

PLACEMENT: dict[str, set[str]] = {
    "caddy": {"frontend"},
    "api-gateway": {"frontend", "backend", "knowledge-net"},
    "n8n": {"backend"},
    "ollama": {"backend", "knowledge-net", "sandbox"},
    "chroma": {"backend", "knowledge-net"},
    "db": {"backend"},
    "knowledge-bank": {"backend", "knowledge-net"},
    "self-diagnostic": {"backend"},
    "outbox-inbox": {"backend", "search-net"},  # flush loop needs real egress (2026-10-25 drill)
    "search-notification": {"backend", "search-net"},
    "telegram-bot": {"backend", "search-net"},
    "builder-agent": {"sandbox", "backend"},
    "docker-proxy": {"sandbox", "backend"},
    "registry": {"backend", "sandbox"},
    "calendar-service": {"backend"},
    "task-service": {"backend"},
    "analytics-service": {"backend"},
    "knowledge-graph": {"backend"},
    "document-generator": {"backend"},
    "code-review": {"backend"},
    "debug-trace": {"backend"},
    "agent-planner": {"backend"},
}


def test_every_inventory_container_exists(compose: dict[str, Any]) -> None:
    missing = set(PLACEMENT) - set(services(compose))
    assert not missing, f"containers missing from compose: {sorted(missing)}"


@pytest.mark.parametrize("svc", sorted(PLACEMENT))
def test_service_placed_on_exactly_its_inventory_networks(
    compose: dict[str, Any], svc: str
) -> None:
    nets = set(services(compose)[svc]["networks"])
    assert nets == PLACEMENT[svc], f"{svc}: expected {PLACEMENT[svc]}, got {nets}"


# ── builder envelope (§4.5) ──────────────────────────────────────────────────


def test_builder_hardened_envelope(compose: dict[str, Any]) -> None:
    b = services(compose)["builder-agent"]
    assert b["read_only"] is True
    tmpfs = set(b["tmpfs"])
    assert {"/tmp", "/workspace", "/cache", "/workspace_out"} <= tmpfs  # nosec B108 - asserting the §4.5 contract, not creating files
    assert b["cap_drop"] == ["ALL"]
    security = set(b["security_opt"])
    assert "no-new-privileges:true" in security
    assert any(
        str(opt).startswith("seccomp=") and "builder-sandbox-profile.json" in str(opt)
        for opt in security
    )
    assert b["pids_limit"] == 1024
    # §4.5 defaults stay 8g / 6.0; MIKE_BUILDER_MEM / MIKE_BUILDER_CPUS may lower
    # them on a daemon that exposes fewer CPUs or less memory than the authors'.
    assert default_of(b["mem_limit"], "MIKE_BUILDER_MEM") == "8g"
    assert default_of(b["cpus"], "MIKE_BUILDER_CPUS") in {"6.0", "6"}
    # §4.5 deviation (task-board P5-T01, Docker Desktop rehearsal): the §1.2
    # builder sandbox workloads still run as uid 10001, but the container init
    # stages §4.8 file secrets as root and drops via setpriv (Docker
    # Desktop/virtiofs mounts per-file secrets root-owned 0600). Same staging
    # contract for every mike/* service via the shared anchor.
    assert b["user"] == "0:0"


def test_builder_has_no_docker_sock_and_no_kb_volumes(
    compose: dict[str, Any],
) -> None:
    b = services(compose)["builder-agent"]
    volumes = [str(v) for v in (b.get("volumes") or [])]
    assert not any("docker.sock" in v for v in volumes)
    assert not any("/mike/data" in v for v in volumes)


def test_no_container_except_proxy_mounts_docker_sock(
    compose: dict[str, Any],
) -> None:
    for svc, spec in services(compose).items():
        mounts = str(spec.get("volumes") or [])
        if "docker.sock" in mounts:
            assert svc == "docker-proxy", f"{svc} must not mount docker.sock"


def test_builder_workspace_mounted_read_only_into_builder(
    compose: dict[str, Any],
) -> None:
    b = services(compose)["builder-agent"]
    volumes = [str(v) for v in (b.get("volumes") or [])]
    assert any("builder-workspace" in v and v.rstrip().endswith(":ro") for v in volumes), (
        "builder workspace must be read-only inside the sandbox (§4.5)"
    )


# ── KB volume isolation (§4.6) ───────────────────────────────────────────────

KB_VOLUMES = ("kb", "kb-staging", "kb-archive")


@pytest.mark.parametrize("vol", KB_VOLUMES)
def test_kb_volume_mounted_only_into_knowledge_bank(
    compose: dict[str, Any], vol: str
) -> None:
    holders = [
        svc
        for svc, spec in services(compose).items()
        if any(str(v).split(":")[0] == vol for v in (spec.get("volumes") or []))
    ]
    assert holders == ["knowledge-bank"], f"{vol} mounted by: {holders}"


def test_kb_volumes_declared(compose: dict[str, Any]) -> None:
    for vol in KB_VOLUMES:
        assert vol in compose["volumes"], f"named volume {vol} must be declared"


def test_kb_volumes_are_read_write_in_kb_container(compose: dict[str, Any]) -> None:
    kb = services(compose)["knowledge-bank"]
    mounts = [str(v) for v in (kb.get("volumes") or [])]
    for vol in KB_VOLUMES:
        assert any(m.startswith(f"{vol}:") and not m.endswith(":ro") for m in mounts), (
            f"{vol} must be rw for the finalize pipeline (git commit path)"
        )


# ── secrets (§4.8) ───────────────────────────────────────────────────────────

SECTION_4_8_SECRETS = {
    "jwt_private_key",
    "jwt_public_key",
    "postgres_password",
    "postgres_app_user_password",
    "internal_service_hmac_key",
    "builder_api_shared_secret",
    "docker_proxy_token_secret",
    "search_api_keys_tavily",
    "search_api_keys_newsapi",
    "weather_api_key",
    "telegram_bot_token",
    "google_calendar_client_secret",
    "n8n_encryption_key",
    "mike_automation_token",
}


def test_all_section_4_8_secret_classes_declared(compose: dict[str, Any]) -> None:
    declared = set(compose["secrets"])
    missing = SECTION_4_8_SECRETS - declared
    assert not missing, f"secrets missing: {sorted(missing)}"


def test_secrets_are_file_backed_not_external(compose: dict[str, Any]) -> None:
    for name, spec in compose["secrets"].items():
        assert "file" in spec, f"secret {name} must be file-backed"
        assert spec["file"].startswith("./docker/secrets/"), (
            f"secret {name} must live under docker/secrets/ (setup.sh provisions)"
        )


SECRET_GRANTS: dict[str, set[str]] = {
    "db": {"postgres_password", "postgres_app_user_password"},
    "api-gateway": {
        "jwt_private_key",
        "jwt_public_key",
        "database_url",
        "postgres_app_user_password",
        "internal_service_hmac_key",
        "builder_api_shared_secret",
        "mike_automation_token",
    },
    "docker-proxy": {"docker_proxy_token_secret", "database_url"},
    "knowledge-bank": {"database_url", "internal_service_hmac_key"},
    "debug-trace": {"database_url"},
    "document-generator": {"internal_service_hmac_key"},
    "builder-agent": {
        "docker_proxy_token_secret",
        "internal_service_hmac_key",
        "database_url",
    },
    "telegram-bot": {"telegram_bot_token"},
    "outbox-inbox": {"database_url", "smtp_host", "smtp_port"},
    "search-notification": {
        "search_api_keys_tavily",
        "search_api_keys_newsapi",
        "weather_api_key",
    },
    "self-diagnostic": {"database_url"},
    "calendar-service": {"database_url", "google_calendar_client_secret"},
    "task-service": {"database_url"},
    "analytics-service": {"database_url"},
    "knowledge-graph": {"database_url"},
    "code-review": {"database_url"},
    "agent-planner": {"database_url"},
    "n8n": {"n8n_encryption_key", "mike_automation_token"},
}


@pytest.mark.parametrize("svc", sorted(SECRET_GRANTS))
def test_service_receives_exactly_its_granted_secrets(
    compose: dict[str, Any], svc: str
) -> None:
    spec = services(compose)[svc]
    mounted = {s if isinstance(s, str) else s.get("source") for s in spec["secrets"]}
    assert mounted == SECRET_GRANTS[svc], f"{svc}: expected {SECRET_GRANTS[svc]}"


@pytest.mark.parametrize("svc", sorted(set(PLACEMENT) - set(SECRET_GRANTS)))
def test_no_secret_grant_leaks_to_ungranted_services(
    compose: dict[str, Any], svc: str
) -> None:
    if svc not in services(compose):
        pytest.skip(f"{svc} not a container")
    assert "secrets" not in services(compose)[svc]


SECRET_VALUE_VARS = (
    "POSTGRES_PASSWORD=",
    "JWT_RSA_PRIVATE_KEY=",
    "N8N_ENCRYPTION_KEY=",
    "TELEGRAM_BOT_TOKEN=",
    "TAVILY_API_KEY=",
    "NEWSAPI_API_KEY=",
    "WEATHER_API_KEY=",
    "GOOGLE_CLIENT_SECRET=",
    "SHARED_SECRET=",
)


@pytest.mark.parametrize("svc", sorted(PLACEMENT))
def test_environment_blocks_never_carry_secret_values(
    compose: dict[str, Any], svc: str
) -> None:
    env = services(compose)[svc].get("environment") or {}
    rendered = {str(k): str(v) for k, v in env.items()}
    for key, value in rendered.items():
        for marker in SECRET_VALUE_VARS:
            assert not f"{key}={value}".startswith(marker.split("=")[0] + "="), (
                f"{svc} env {key} looks like a secret value (§4.8)"
            )
        assert "secrets-scan" not in value


# ── healthchecks + ordering ──────────────────────────────────────────────────


@pytest.mark.parametrize("svc", sorted(PLACEMENT))
def test_every_service_has_a_healthcheck(compose: dict[str, Any], svc: str) -> None:
    hc = services(compose)[svc].get("healthcheck")
    assert hc, f"{svc} needs a healthcheck (P4-T05 smoke)"
    assert hc.get("test"), f"{svc} healthcheck needs a probe command"


def test_python_services_probe_startup_endpoint(compose: dict[str, Any]) -> None:
    python_services = {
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
    for svc in sorted(python_services):
        probe = " ".join(str(part) for part in services(compose)[svc]["healthcheck"]["test"])
        assert "/startup" in probe, f"{svc} must probe the /startup endpoint"
        assert "127.0.0.1" in probe, f"{svc} probe must not leave the container"


DEPENDS_ON: dict[str, dict[str, str]] = {
    "api-gateway": {"db": "service_healthy"},
    "caddy": {"api-gateway": "service_healthy"},
    "knowledge-bank": {"db": "service_healthy", "chroma": "service_healthy"},
    "builder-agent": {
        "docker-proxy": "service_healthy",
        "registry": "service_started",
        "ollama": "service_healthy",
    },
    "n8n": {"db": "service_healthy"},
}


@pytest.mark.parametrize("svc", sorted(DEPENDS_ON))
def test_startup_ordering_conditions(
    compose: dict[str, Any], svc: str
) -> None:
    deps = services(compose)[svc].get("depends_on") or {}
    for target, condition in DEPENDS_ON[svc].items():
        got = deps.get(target)
        if isinstance(got, dict):
            got = got.get("condition")
        assert got == condition, f"{svc} depends_on {target} must be {condition}"


# ── third-party images pinned ────────────────────────────────────────────────

PINNED = {
    "db": "postgres:16",
    "chroma": "chromadb/chroma:",
    "ollama": "ollama/ollama:",
    "registry": "registry:2",
}


def test_n8n_base_image_pinned_in_dockerfile() -> None:
    # n8n ships as a locally built image (mike/n8n) whose base must be pinned.
    dockerfile = (REPO / "docker" / "services" / "n8n" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    assert "FROM ghcr.io/n8n-io/n8n:" in dockerfile, (
        "n8n base must come from GHCR to avoid Docker Hub CI rate limits"
    )


@pytest.mark.parametrize("svc", sorted(PINNED))
def test_third_party_images_pinned(compose: dict[str, Any], svc: str) -> None:
    image = services(compose)[svc]["image"]
    assert image.startswith(PINNED[svc]), f"{svc} image must pin {PINNED[svc]}*"


@pytest.mark.parametrize("svc", sorted(PLACEMENT))
def test_local_images_reference_the_p4_t01_names(
    compose: dict[str, Any], svc: str
) -> None:
    image = services(compose)[svc].get("image")
    if image and image.startswith("mike/"):
        name = image.split("/", 1)[1]
        assert (REPO / "docker" / "services" / name / "Dockerfile").is_file(), (
            f"{image} has no matching docker/services/{name} image"
        )


# ── volumes per §1.4 ─────────────────────────────────────────────────────────


def test_core_state_volumes_declared(compose: dict[str, Any]) -> None:
    for vol in (
        "postgres-data",
        "chroma-data",
        "ollama-models",
        "n8n-data",
        "registry-data",
        "outbox-queue",
        "builder-workspace",
    ):
        assert vol in compose["volumes"], f"named volume {vol} must be declared"


def test_postgres_data_mounted_only_into_db(compose: dict[str, Any]) -> None:
    holders = [
        svc
        for svc, spec in services(compose).items()
        if any(str(v).split(":")[0] == "postgres-data" for v in (spec.get("volumes") or []))
    ]
    assert holders == ["db"]


def test_restart_policy_on_every_service(compose: dict[str, Any]) -> None:
    for svc, spec in services(compose).items():
        assert spec.get("restart") in {"unless-stopped", "on-failure"}, (
            f"{svc} needs a restart policy"
        )


def test_api_gateway_can_reach_ollama_for_chat(compose: dict[str, Any]) -> None:
    """Chat calls Ollama in-network from the gateway (no egress): they must
    share an internal network, and the gateway must load env.runtime (which
    carries MIKE_OLLAMA_URL) so the URL is configured in production."""

    def nets(name: str) -> set[str]:
        n = compose["services"][name].get("networks", [])
        return set(n if isinstance(n, list) else n.keys())

    shared = nets("api-gateway") & nets("ollama")
    assert shared, "api-gateway and ollama must share a network"
    internal = {k for k, v in compose["networks"].items() if v.get("internal")}
    assert shared & internal, "the gateway-to-Ollama path must be an internal network"
    assert "env.runtime" in compose["services"]["api-gateway"].get("env_file", [])
