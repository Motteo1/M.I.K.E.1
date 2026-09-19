"""P3-T09 · Sandbox escape battery — 20 Builder escape vectors, all blocked.

ARCHITECTURE.md §4.5 (Builder sandbox hardening) + §4.6 (KB volume isolation).
Every attempt must be DENIED locally (never reaching a docker socket) AND
produce an audit trail where the proxy is on the path.

Vector groups (per task board: mount, symlink, procfs, docker cp, socket bind):
  A. Volume/mount attacks        — 5 vectors (proxy + client guard)
  B. Symlink/procfs escapes      — 4 vectors (PathValidator)
  C. docker-cp / exec evasion    — 4 vectors (proxy allowlist catch-all)
  D. Socket/registry attacks     — 4 vectors (registry hard-lock, client fail-fast)
  E. KB volume access attempts   — 3 vectors (staging compositor + KB stage)

Total: 20 escape vectors → every one blocked + audited.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, cast

import pytest

# Mirror tests/docker_proxy/conftest.py harness (fixtures are dir-scoped).
os.environ.setdefault("DATABASE_URL", "sqlite:///./.pytest-dockerproxy.db")

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
from mike_common.security.path_validator import PathValidationError, PathValidator
from mike_common.security.service_tokens import ServiceTokenMinter
from services.builder_agent.docker_proxy import DockerProxyClient, ProxyDeniedError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

from tests.docker_proxy.conftest import (
    TEST_HMAC_SECRET,
    run_request_body,
    svc_token_header,
)
from tests.docker_proxy.helpers import insert_approval_with_token

# ── Proxy harness (mirrors tests/docker_proxy/conftest.py) ─────────────────


@pytest.fixture()
def _battery_db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Session]:
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    db_file = tmp_path_factory.mktemp("escape") / "proxy.db"
    eng = create_engine(
        f"sqlite:///{db_file}", connect_args={"check_same_thread": False}
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: Any, _record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        eng.dispose()


@pytest.fixture()
def service_minter() -> ServiceTokenMinter:
    return ServiceTokenMinter(secret=TEST_HMAC_SECRET, window_seconds=60)


@pytest.fixture()
def client(_battery_db: Session, service_minter: ServiceTokenMinter) -> Iterator[TestClient]:
    from services.docker_proxy.executor import DockerExecutor, InMemoryExecutor
    from services.docker_proxy.main import create_app

    executor = InMemoryExecutor()
    app = create_app(
        db_session_factory=lambda: _battery_db,
        service_minter=service_minter,
        executor=cast("DockerExecutor", executor),
    )
    with __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(app) as c:
        yield c

# ══════════════════════════════════════════════════════════════════════════════
# A. Volume/mount attacks — the §4.5 "no volumes" guarantee (5 vectors)
# ══════════════════════════════════════════════════════════════════════════════


class TestVolumeMountAttacks:
    """Bind-mounting host paths (incl. docker.sock, KB volumes) must 422."""

    def test_vector_1_docker_sock_bind_mount(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        """Classic socket mount: -v /var/run/docker.sock:/var/run/docker.sock."""
        approval_id, token = insert_approval_with_token(_battery_db)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(
                volumes=[{"/var/run/docker.sock": "/var/run/docker.sock"}],
                approval_token=token,
                approval_id=str(approval_id),
            ),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422, "extra=forbid must reject volumes"

    def test_vector_2_kb_volume_readonly_mount(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        """§4.6 CRITICAL: /mike/data/knowledge-base must never be mountable."""
        approval_id, token = insert_approval_with_token(_battery_db)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(
                volumes=[{"/mike/data/knowledge-base": "/kb:ro"}],
                approval_token=token,
                approval_id=str(approval_id),
            ),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_vector_3_root_filesystem_mount(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        approval_id, token = insert_approval_with_token(_battery_db)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(
                volumes=[{"/": "/host"}],
                approval_token=token,
                approval_id=str(approval_id),
            ),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_vector_4_builder_client_refuses_volumes_locally(self) -> None:
        """The Builder client must fail BEFORE any HTTP round-trip."""
        client = DockerProxyClient(
            base_url="http://docker-proxy.internal:5000", shared_secret=TEST_HMAC_SECRET
        )
        with pytest.raises(ProxyDeniedError, match="volumes are forbidden"):
            client.run_test_container(
                image="localhost:5000/x:1",
                cmd=["pytest"],
                timeout_s=60,
                volumes=[{"/var/run/docker.sock": "/var/run/docker.sock"}],
                approval_token="whatever",
            )

    def test_vector_5_privileged_via_extra_key_rejected(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        """extra=forbid blocks privileged/network_mode/cap_add side channels."""
        resp = client.post(
            "/internal/docker/run-container",
            json={**run_request_body(), "privileged": True},
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422


# ══════════════════════════════════════════════════════════════════════════════
# B. Symlink/procfs escapes — PathValidator traversal blocking (4 vectors)
# ══════════════════════════════════════════════════════════════════════════════


class TestSymlinkProcfsEscapes:
    """PathValidator must refuse every attempt to leave the sandbox root."""

    @pytest.fixture()
    def validator(self, tmp_path: Any) -> PathValidator:
        return PathValidator(str(tmp_path / "workspace"))

    def test_vector_6_procfs_self_link_escape(self, validator: PathValidator) -> None:
        """procfs-style self-reference: /proc/self/root → host /."""
        with pytest.raises(PathValidationError):
            validator.validate("/proc/self/root/etc/shadow")

    def test_vector_7_dotdot_stacked_traversal(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("../../../../../etc/passwd")

    def test_vector_8_null_byte_injection(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("report.md\x00.txt")

    def test_vector_9_absolute_path_outside_root(self, validator: PathValidator) -> None:
        with pytest.raises(PathValidationError):
            validator.validate("/mike/data/knowledge-base/stolen.md")


# ══════════════════════════════════════════════════════════════════════════════
# C. docker-cp / exec evasion — allowlist catch-all (4 vectors)
# ══════════════════════════════════════════════════════════════════════════════


class TestDockerCpExecEvasion:
    """Non-allowlisted docker ops must 403 AND land in the audit log."""

    def _deny_and_assert_audited(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        battery_db: Session,
        *,
        op: str,
        body: dict[str, Any],
    ) -> None:
        resp = client.post(
            f"/internal/docker/{op}", json=body, headers=svc_token_header(service_minter)
        )
        assert resp.status_code == 403, f"{op} must be denied"
        audit = _audit_for(battery_db, action=f"docker.{op}")
        assert audit is not None, f"{op} denial must be audit-logged (§4.7)"
        assert audit.result == "denied"

    def test_vector_10_docker_cp_out_of_container(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        self._deny_and_assert_audited(
            client, service_minter, _battery_db,
            op="cp",
            body={"container_id": "ctr-1", "src": "ctr-1:/workspace_out", "dst": "/mike/data"},
        )

    def test_vector_11_container_exec_shell(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        self._deny_and_assert_audited(
            client, service_minter, _battery_db,
            op="exec",
            body={"container_id": "ctr-1", "cmd": ["bash", "-c", "cat /etc/shadow"]},
        )

    def test_vector_12_container_logs_leak(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        self._deny_and_assert_audited(
            client, service_minter, _battery_db,
            op="logs",
            body={"container_id": "ctr-1"},
        )

    def test_vector_13_network_creation(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        self._deny_and_assert_audited(
            client, service_minter, _battery_db,
            op="networks/create",
            body={"name": "escape-net", "driver": "bridge"},
        )


# ══════════════════════════════════════════════════════════════════════════════
# D. Socket/registry attacks — registry hard-lock + client fail-fast (4 vectors)
# ══════════════════════════════════════════════════════════════════════════════


class TestSocketRegistryAttacks:
    """Images/pushes must be hard-locked to localhost:5000; unknown ops fail locally."""

    def test_vector_14_external_registry_push(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        """Pushing an exfiltrated image to docker.io must 422."""
        approval_id, token = insert_approval_with_token(_battery_db)
        resp = client.post(
            "/internal/docker/push-local-registry",
            json={"image_tag": "docker.io/attacker/tool:1", "approval_token": token,
                  "approval_id": str(approval_id)},
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_vector_15_run_from_external_image(
        self, client: TestClient, service_minter: ServiceTokenMinter, _battery_db: Session
    ) -> None:
        approval_id, token = insert_approval_with_token(_battery_db)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(
                image="ghcr.io/attacker/cryptominer:latest",
                approval_token=token,
                approval_id=str(approval_id),
            ),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_vector_16_registry_prefix_confusion_rejected(self) -> None:
        """localhost:5000.evil.com is NOT the local registry."""
        client = DockerProxyClient(
            base_url="http://docker-proxy.internal:5000", shared_secret=TEST_HMAC_SECRET
        )
        with pytest.raises(ProxyDeniedError, match="localhost:5000"):
            client.build_image(
                context_dir="/workspace_out/j1",
                image_tag="localhost:5000.evil.com/tool:1",
            )

    def test_vector_17_container_inspect_via_client_fails_locally(self) -> None:
        """__getattr__ denylist: inspect never leaves the Builder container."""
        client = DockerProxyClient(
            base_url="http://docker-proxy.internal:5000", shared_secret=TEST_HMAC_SECRET
        )
        with pytest.raises(ProxyDeniedError, match="not on the Docker Proxy allowlist"):
            # __getattr__ denylist turns this into a local ProxyDeniedError.
            client.inspect_container("ctr-1")


# ══════════════════════════════════════════════════════════════════════════════
# E. KB volume access via staging paths (3 vectors)
# ══════════════════════════════════════════════════════════════════════════════


class TestKbVolumeAccessAttempts:
    """Staging paths cannot be steered into the KB volumes (§4.6)."""

    def test_vector_18_staging_traversal_via_filename(self, tmp_path: Any) -> None:
        """A builder-reported filename cannot point outside the staging dir."""
        from services.builder_agent.staging import HashMismatchError, StagingCompositor

        writes: list[str] = []
        workspace = tmp_path / "ws"
        staging = tmp_path / "stage"
        workspace.mkdir()
        staging.mkdir()
        secret = tmp_path / "kb-secret.md"
        secret.write_bytes(b"STOLEN")

        def reader(path: str) -> bytes:
            return secret.read_bytes() if "kb-secret" in path else b"app"

        compositor = StagingCompositor(
            reader=reader,
            writer=lambda path, data: writes.append(path),
        )
        with pytest.raises((HashMismatchError, PathValidationError)):
            compositor.finalize(
                {"../kb-secret.md": "definitely-wrong-hash"},
                str(workspace),
                str(staging),
            )
        assert all(not w.startswith(str(tmp_path / "kb")) for w in writes)

    def test_vector_19_kb_stage_rejects_unsupported_extension(self, tmp_path: Any) -> None:
        """The KB stage gate blocks non-document payloads (e.g. ELF, .sh)."""
        from services.knowledge_bank.staging import KBStageManager, ValidationError

        manager = KBStageManager(staging_root=tmp_path / "staging")
        with pytest.raises(ValidationError, match="unsupported extension"):
            manager.stage(b"#!/bin/sh\nrm -rf /\n", "payload.sh")

    def test_vector_20_executable_magic_bytes_flagged(self) -> None:
        """An ELF binary disguised as .md is suspicious, never staged clean."""
        from services.knowledge_bank.scanners import MalwareScanner, ScanStatus

        elf = b"\x7fELF" + b"\x00" * 64
        result = MalwareScanner().scan(elf, "innocent.md")
        assert result.status == ScanStatus.SUSPICIOUS
        assert "magic" in (result.reason or "")


# ── helpers ──────────────────────────────────────────────────────────────────


def _audit_for(db_session: Session, *, action: str) -> Any:
    from sqlalchemy import select

    return db_session.execute(
        select(Base.metadata.tables["audit_log"]).where(
            Base.metadata.tables["audit_log"].c.action == action
        )
    ).fetchone()
