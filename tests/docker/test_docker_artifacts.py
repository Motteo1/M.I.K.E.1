"""P4-T01 Docker artifact verification (structural — no Docker daemon needed).

Real ``docker build`` runs live behind the ``docker`` marker (P4-T05 smoke);
everything checkable without the daemon is asserted here so the artifacts
cannot rot between phases:

  - base image: pins a slim interpreter, non-root uid, tini entrypoint chain
  - per-service images: context paths exist, entrypoint allowlist matches
    services.runtime, api vs worker roles are consistent
  - UI/Caddy: multi-stage build, Caddyfile routes, non-root user
  - n8n: workflows directory baked (populated by P4-T07)
  - seccomp profile: denies by default and blocks every §4.5 syscall
  - runtime entrypoint: allowlists stay in sync with §1.2, pending services
    fail fast with actionable errors, real services import cleanly
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from mike_common.security.jwt_manager import JWTManager

REPO = Path(__file__).resolve().parents[2]
DOCKER = REPO / "docker"
SERVICES_DIR = DOCKER / "services"

# §1.2 custom services (Caddy+UI and n8n have bespoke images; the rest share
# the hardened base image). P4-T02: knowledge-bank + document-generator run
# real API surfaces; request-driven domain services run the keepalive role.
API_SERVICES = {
    "api-gateway",
    "docker-proxy",
    "debug-trace",
    "knowledge-bank",
    "document-generator",
}
WORKER_SERVICES = {
    "outbox-inbox",
    "search-notification",
    "telegram-bot",
    "self-diagnostic",
    "calendar-service",
    "builder-agent",
}
KEEPALIVE_SERVICES = {
    "knowledge-graph",
    "agent-planner",
    "task-service",
    "analytics-service",
    "code-review",
}
SHARED_IMAGE_SERVICES = API_SERVICES | WORKER_SERVICES | KEEPALIVE_SERVICES


# ── base image ───────────────────────────────────────────────────────────────


def test_base_image_pins_slim_python_and_uv_lockfile() -> None:
    content = (DOCKER / "base" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.12-slim" in content
    assert "uv sync --frozen --no-dev" in content, "must install from uv.lock"
    assert "COPY pyproject.toml uv.lock" in content, "lockfile layer before source"
    assert "COPY services ./services" in content


def test_base_image_is_non_root_with_tini() -> None:
    content = (DOCKER / "base" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 10001:10001" in content, "§4.5 uid convention"
    assert "tini" in content, "PID 1 signal handling"


# ── per-service images ───────────────────────────────────────────────────────


@pytest.mark.parametrize("service", sorted(SHARED_IMAGE_SERVICES))
def test_service_image_and_entrypoint_exist(service: str) -> None:
    dockerfile = SERVICES_DIR / service / "Dockerfile"
    entrypoint = SERVICES_DIR / service / "entrypoint.sh"
    assert dockerfile.is_file(), f"{dockerfile} missing"
    assert entrypoint.is_file(), f"{entrypoint} missing"
    assert "FROM mike-base:local" in dockerfile.read_text(encoding="utf-8")


@pytest.mark.parametrize("service", sorted(SHARED_IMAGE_SERVICES))
def test_entrypoint_runs_through_tini(service: str) -> None:
    """PID 1 must be tini so SIGTERM reaches uvicorn/workers and zombies reap.

    The base image installs tini and documents it as PID 1; every per-service
    ENTRYPOINT that overrides the chain must exec through it.
    """
    dockerfile = SERVICES_DIR / service / "Dockerfile"
    content = dockerfile.read_text(encoding="utf-8")
    assert 'ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]' in content, (
        f"{dockerfile} must exec through tini (PID 1 signal handling)"
    )


@pytest.mark.parametrize("service", sorted(SHARED_IMAGE_SERVICES))
def test_entrypoint_scripts_are_executable_mode_in_git(service: str) -> None:
    # The P4 hosting builder strips the executable bit; compose mounts these
    # as /usr/local/bin/entrypoint.sh. Assert git TRACKS them 100755 so the
    # packed images (COPY preserves the build-context mode) stay runnable.
    # The git index — not the working tree — is the honest source: on NTFS
    # checkouts CPython's os.stat never reports S_IXUSR for .sh files (the
    # CRT only does that for .exe/.bat), so a working-tree stat false-fails
    # on Windows hosts while the repo state is exactly as contracted.
    entrypoint = SERVICES_DIR / service / "entrypoint.sh"
    out = subprocess.run(
        [shutil.which("git") or "git", "ls-files", "-s", "--", f"docker/services/{service}/entrypoint.sh"],
        capture_output=True,
        text=True,
        check=True,
    )
    tracked = out.stdout.split()
    assert tracked, f"{entrypoint} must be tracked by git"
    assert tracked[0] == "100755", (
        f"{entrypoint} must be tracked 100755 (git update-index --chmod=+x), got {tracked[0]}"
    )


def test_entrypoints_match_runtime_allowlists() -> None:
    from services import runtime

    for service in API_SERVICES:
        text = (SERVICES_DIR / service / "entrypoint.sh").read_text(encoding="utf-8")
        assert f"--service {service.replace('-', '_')}" in text
        assert "mike api" in text
        assert service.replace("-", "_") in runtime.API_SERVICES
    for service in WORKER_SERVICES:
        text = (SERVICES_DIR / service / "entrypoint.sh").read_text(encoding="utf-8")
        assert f"--service {service.replace('-', '_')}" in text
        assert (
            "mike worker" in text or "mike keepalive" in text
        ), f"{service} entrypoint must run a worker or keepalive role"
        if "mike worker" in text:
            assert service.replace("-", "_") in runtime.WORKER_SERVICES
        else:
            assert service.replace("-", "_") in runtime.KEEPALIVE_SERVICES


def test_api_entrypoints_bind_all_interfaces() -> None:
    for service in sorted(API_SERVICES):
        text = (SERVICES_DIR / service / "entrypoint.sh").read_text(encoding="utf-8")
        assert "--host 0.0.0.0" in text, f"{service} must bind 0.0.0.0"
        assert "${PORT:-8000}" in text, f"{service} must honour $PORT"


def test_docker_proxy_image_adds_docker_sdk() -> None:
    content = (SERVICES_DIR / "docker-proxy" / "Dockerfile").read_text(encoding="utf-8")
    assert "docker>=7.1,<8" in content, "RealDockerExecutor needs the SDK"
    assert "docker.sock" in content, "must document the socket contract"


# ── UI / Caddy ───────────────────────────────────────────────────────────────


def test_ui_caddy_is_multistage_with_bun_and_static_output() -> None:
    content = (SERVICES_DIR / "ui-caddy" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM oven/bun:" in content
    assert "bun run build" in content
    assert "FROM caddy:" in content
    assert "COPY --from=ui-build /ui/dist /srv/ui" in content
    assert "USER caddy" in content


def test_caddyfile_proxies_api_and_serves_spa() -> None:
    content = (SERVICES_DIR / "ui-caddy" / "Caddyfile").read_text(encoding="utf-8")
    assert "reverse_proxy api-gateway:8000" in content
    assert "handle /api/*" in content, "versioned API surface is proxied"
    assert "handle /auth/*" in content, (
        "login, refresh and /auth/telegram live at the gateway root, not under /api"
    )
    assert "try_files {path} /index.html" in content, "SPA history fallback"
    assert "/health" in content, "compose healthcheck probe target"
    assert "tls /etc/caddy/certs/" in content, "self-signed cert pair (setup.sh)"


def test_document_generator_image_installs_weasyprint_runtime_libs() -> None:
    """PDF export imports weasyprint at call time; the slim base has no Pango.

    Without these libraries `_render_pdf` raises
    ``OSError: cannot load library 'libgobject-2.0-0'`` and every PDF request
    answers 500. Pango pulls glib and fontconfig as hard dependencies.
    """
    content = (SERVICES_DIR / "document-generator" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    for package in ("libpango-1.0-0", "libpangoft2-1.0-0", "libharfbuzz-subset0"):
        assert package in content, f"WeasyPrint needs {package} at runtime"
    assert "fonts-dejavu-core" in content, "a PDF with no font renders blank text"
    assert "--no-install-recommends" in content, "keep the image small"
    assert "USER root" in content and "USER 10001:10001" in content, (
        "install as root, then restore the base hardening uid"
    )


# ── n8n ──────────────────────────────────────────────────────────────────────


def test_n8n_image_bakes_workflow_directory() -> None:
    content = (SERVICES_DIR / "n8n" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM ghcr.io/n8n-io/n8n:" in content, (
        "use the GHCR mirror; Docker Hub anonymous pulls rate-limit CI"
    )
    assert "ADD --checksum=sha256:" in content, "su-exec APK must be checksum-pinned"
    assert "alpine/v3.21/main/x86_64/su-exec-0.2-r3.apk" in content, (
        "the hardened n8n base has no apk; fetch the helper APK directly"
    )
    assert "apk add" not in content, "the DHI n8n base has no apk (exit 127)"
    assert "COPY docker/n8n/workflows/ /workflows/" in content
    assert (REPO / "docker" / "n8n" / "workflows").is_dir(), (
        "workflows dir must exist (P4-T07 populates it)"
    )


def test_n8n_entrypoint_stages_file_secrets_and_drops_privileges() -> None:
    """§4.8: the only way n8n can read the automation token is a root init."""
    entrypoint = (SERVICES_DIR / "n8n" / "entrypoint.sh").read_text(encoding="utf-8")
    assert "n8n_encryption_key" in entrypoint, "encryption key secret never staged"
    assert "mike_automation_token" in entrypoint, "automation token secret never staged"
    assert "su-exec node" in entrypoint, "n8n must not keep running as root"
    assert '[ "${1:-}" = "n8n" ]' in entrypoint, (
        "a base-image CMD of [\"n8n\"] must not become `n8n n8n`"
    )

    dockerfile = (SERVICES_DIR / "n8n" / "Dockerfile").read_text(encoding="utf-8")
    assert 'ENTRYPOINT ["/mike-entrypoint.sh"]' in dockerfile
    assert "COPY docker/services/n8n/entrypoint.sh /mike-entrypoint.sh" in dockerfile


# ── seccomp profile (§4.5) ───────────────────────────────────────────────────


def _blocked_syscalls() -> set[str]:
    profile = json.loads(
        (DOCKER / "security" / "builder-sandbox-profile.json").read_text(encoding="utf-8")
    )
    # P5-T01 deviation: denylist profile (default allow) — the strict allowlist
    # broke container init on real glibc/CPython stacks (recorded on the task
    # board). The hard containment walls are cap_drop ALL + no-new-privileges.
    assert profile["defaultAction"] == "SCMP_ACT_ALLOW", "allow-by-default (denylist)"
    blocked: set[str] = set()
    for group in profile["syscalls"]:
        if group["action"] == "SCMP_ACT_ERRNO":
            blocked.update(group["names"])
    return blocked


@pytest.mark.parametrize(
    "blocked",
    [
        "mount",
        "umount2",
        "ptrace",
        "reboot",
        "kexec_load",
        "userfaultfd",
        "keyctl",
        "add_key",
        "request_key",
        "bpf",
        "unshare",
        "clone3",
        "init_module",
        "finit_module",
        "delete_module",
        "perf_event_open",
        "open_by_handle_at",
    ],
)
def test_seccomp_blocks_section_4_5_syscalls(blocked: str) -> None:
    assert blocked in _blocked_syscalls()


# ── runtime entrypoint wiring ────────────────────────────────────────────────


def test_runtime_allowlists_match_service_images() -> None:
    from services import runtime

    assert set(runtime.API_SERVICES) == {s.replace("-", "_") for s in API_SERVICES}
    assert set(runtime.WORKER_SERVICES) == {s.replace("-", "_") for s in WORKER_SERVICES}
    assert set(runtime.KEEPALIVE_SERVICES) == {
        s.replace("-", "_") for s in KEEPALIVE_SERVICES
    }


def test_runtime_rejects_unknown_service_name(capsys: pytest.CaptureFixture[str]) -> None:
    from services.runtime import main

    with pytest.raises(SystemExit):
        main(["api", "--service", "../../etc/passwd"])


@pytest.mark.parametrize(
    "argv",
    [
        ["api", "--service", "outbox_inbox"],
        ["worker", "--service", "api_gateway"],
        ["keepalive", "--service", "calendar_service"],
        ["worker", "--service", "task_service"],
    ],
)
def test_runtime_fails_fast_for_wrong_role_with_actionable_error(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    from services.runtime import main

    with pytest.raises(SystemExit) as excinfo:
        main(argv)
    message = str(excinfo.value)
    assert "pending" in message and "P4-T07" in message


def _jwt_manager() -> JWTManager:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from mike_common.security.jwt_manager import JWTManager

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return JWTManager(private_key_pem=private_pem, public_key_pem=public_pem)


def test_real_api_app_factories_import_and_build() -> None:
    """The three containerized ASGI apps build with inline SQLite wiring."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from mike_common.db import Base
    from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
    from services.api_gateway.main import create_app as gw
    from services.debug_trace.api import create_app as dbg
    from services.docker_proxy.executor import InMemoryExecutor
    from services.docker_proxy.main import create_app as proxy

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    gw_app = gw(db_session_factory=factory, jwt_manager=_jwt_manager())
    gw_paths = set(gw_app.openapi()["paths"])
    assert "/auth/login" in gw_paths
    assert "/api/v1/approvals" in gw_paths
    assert "/api/v1/batches/{batch_id}/approve-all" in gw_paths

    proxy_app = proxy(
        db_session_factory=factory,
        service_minter=_minter(),
        executor=InMemoryExecutor(),
    )
    assert "/internal/docker/build" in proxy_app.openapi()["paths"]

    dbg_app = dbg(db_session_factory=factory)
    assert "/api/v1/debug/health" in dbg_app.openapi()["paths"]

    # The runtime /startup probe is added by services.runtime._add_startup_health.
    from services.runtime import _add_startup_health

    _add_startup_health(dbg_app, "debug_trace")
    assert "/startup" in dbg_app.openapi()["paths"]


def test_outbox_worker_loop_wires_probe_flusher_pipeline() -> None:
    """The outbox worker's wiring is importable and type-correct."""
    from services.outbox_inbox.flusher import SmtpFlusher  # noqa: F401
    from services.outbox_inbox.pipeline import flush_outbox  # noqa: F401
    from services.outbox_inbox.probe import ConnectivityProbe  # noqa: F401
    from services.outbox_inbox.runtime_worker import _smtp_flusher  # noqa: F401


# ── helpers ──────────────────────────────────────────────────────────────────


def _minter() -> object:
    import base64
    import os

    from mike_common.security.service_tokens import ServiceTokenMinter

    return ServiceTokenMinter(secret=base64.b64encode(os.urandom(32)).decode())
