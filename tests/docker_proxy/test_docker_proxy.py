"""Docker Proxy API tests: auth, allowlist, token gate, audit (P2-T08).

Specs: ARCHITECTURE.md §4.5 (allowlist), §4.7 (audit logging),
internal endpoint table (§ service-to-service auth).
"""

from __future__ import annotations

import base64
import time
import uuid

import pytest
from fastapi.testclient import TestClient  # noqa: TC002 - runtime fixture type
from sqlalchemy.orm import Session  # noqa: TC002 - runtime fixture type

from mike_common.security.service_tokens import ServiceTokenError, ServiceTokenMinter
from tests.docker_proxy.conftest import (
    TEST_HMAC_SECRET,
    build_request_body,
    run_request_body,
    svc_token_header,
)


def _mint(secret: str = TEST_HMAC_SECRET, **kw: object) -> str:
    minter = ServiceTokenMinter(secret=secret, window_seconds=60)
    return minter.mint(sender=str(kw.get("sender", "api-gateway")), audience="docker-proxy")


class TestServiceAuth:
    def test_missing_token_is_401(self, client: TestClient) -> None:
        resp = client.post("/internal/docker/build", json=build_request_body())
        assert resp.status_code == 401

    def test_invalid_token_is_401(self, client: TestClient) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers={"X-Service-Token": "not.a.token"},
        )
        assert resp.status_code == 401

    def test_tampered_token_is_401(self, client: TestClient) -> None:
        token = _mint()
        tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers={"X-Service-Token": tampered},
        )
        assert resp.status_code == 401

    def test_wrong_audience_is_401(self, client: TestClient) -> None:
        minter = ServiceTokenMinter(secret=TEST_HMAC_SECRET, window_seconds=60)
        token = minter.mint(sender="api-gateway", audience="knowledge-bank")
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers={"X-Service-Token": token},
        )
        assert resp.status_code == 401

    def test_expired_token_is_401(self, client: TestClient) -> None:
        minter = ServiceTokenMinter(secret=TEST_HMAC_SECRET, window_seconds=1)
        token = minter.mint(sender="api-gateway", audience="docker-proxy")
        time.sleep(1.1)
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers={"X-Service-Token": token},
        )
        assert resp.status_code == 401

    def test_wrong_secret_is_401(self, client: TestClient) -> None:
        other = base64.b64encode(b"x" * 32).decode()
        token = _mint(secret=other)
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers={"X-Service-Token": token},
        )
        assert resp.status_code == 401

    def test_builder_sender_accepted(self, client: TestClient, service_minter: ServiceTokenMinter) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers=svc_token_header(service_minter, sender="builder-agent"),
        )
        assert resp.status_code == 200

    def test_unknown_sender_rejected(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers=svc_token_header(service_minter, sender="mystery-service"),
        )
        assert resp.status_code == 401


class TestAllowlist:
    def test_build_allowed(self, client: TestClient, service_minter: ServiceTokenMinter) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["image_tag"] == "localhost:5000/mike/tool:abc123"

    def test_run_container_allowed(
        self, client: TestClient, service_minter: ServiceTokenMinter, db_session: Session
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(approval_token=token, approval_id=str(approval_id)),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200

    def test_stop_container_allowed(
        self, client: TestClient, service_minter: ServiceTokenMinter, db_session: Session
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        resp = client.post(
            "/internal/docker/stop-container",
            json={"container_id": "ctr-1", "approval_token": token, "approval_id": str(approval_id)},
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200

    def test_push_local_registry_allowed(
        self, client: TestClient, service_minter: ServiceTokenMinter, db_session: Session
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        resp = client.post(
            "/internal/docker/push-local-registry",
            json={
                "image_tag": "localhost:5000/mike/tool:abc123",
                "approval_token": token,
                "approval_id": str(approval_id),
            },
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200

    def test_unlisted_op_is_403(self, client: TestClient, service_minter: ServiceTokenMinter) -> None:
        for path in (
            "/internal/docker/exec",
            "/internal/docker/logs",
            "/internal/docker/volumes",
            "/internal/docker/networks",
        ):
            resp = client.post(
                path,
                json={"anything": True},
                headers=svc_token_header(service_minter),
            )
            assert resp.status_code == 403, f"{path} should be denied"

    def test_get_on_internal_api_is_405(self, client: TestClient, service_minter: ServiceTokenMinter) -> None:
        resp = client.get(
            "/internal/docker/build",
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 405


class TestGuards:
    def test_build_non_local_registry_422(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(image_tag="docker.io/malware:latest"),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_push_non_local_registry_422(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/push-local-registry",
            json={"image_tag": "ghcr.io/evil/tool:1"},
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_run_with_volumes_422(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(volumes=[{"/host": "/ctr"}]),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_run_with_network_422(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(network="bridge"),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422

    def test_run_network_disabled_must_be_true(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(network_disabled=False),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 422


class TestApprovalTokenGate:
    def test_run_container_requires_token(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(),
            headers=svc_token_header(service_minter),
        )
        # run-container requires approval_token per spec; without → 403
        assert resp.status_code == 403
        assert "approval" in resp.json()["detail"].lower()

    def test_run_container_with_valid_token(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(approval_token=token, approval_id=str(approval_id)),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200

    def test_run_container_with_used_token_fails(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        body = run_request_body(approval_token=token, approval_id=str(approval_id))
        headers = svc_token_header(service_minter)
        first = client.post("/internal/docker/run-container", json=body, headers=headers)
        assert first.status_code == 200
        second = client.post("/internal/docker/run-container", json=body, headers=headers)
        assert second.status_code == 403

    def test_stop_container_requires_token(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/stop-container",
            json={"container_id": "ctr-1"},
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code in (403, 422)

    def test_push_registry_requires_token(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/push-local-registry",
            json={"image_tag": "localhost:5000/mike/tool:abc123"},
            headers=svc_token_header(service_minter),
        )
        # push is stateful → also gated
        assert resp.status_code == 403
        assert "approval" in resp.json()["detail"].lower()

    def test_build_does_not_require_token(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200


class TestAuditLog:
    def test_allowed_op_writes_audit(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers=svc_token_header(service_minter),
        )
        rows = db_session.execute(
            __import__("sqlalchemy").text(
                "SELECT action, result, actor FROM audit_log"
            )
        ).fetchall()
        assert any(
            r.action.startswith("docker.") and r.result == "success" and r.actor == "api-gateway"
            for r in rows
        )

    def test_denied_op_writes_audit(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        client.post(
            "/internal/docker/exec",
            json={"container_id": "x", "cmd": ["sh"]},
            headers=svc_token_header(service_minter),
        )
        rows = db_session.execute(
            __import__("sqlalchemy").text(
                "SELECT action, result FROM audit_log"
            )
        ).fetchall()
        assert any(r.action == "docker.exec" and r.result == "denied" for r in rows)

    def test_failed_auth_writes_audit(
        self, client: TestClient, db_session: Session
    ) -> None:
        client.post("/internal/docker/build", json=build_request_body())
        rows = db_session.execute(
            __import__("sqlalchemy").text(
                "SELECT action, result FROM audit_log"
            )
        ).fetchall()
        assert any(r.result == "denied" for r in rows)


class TestExecutorBehaviour:
    def test_build_returns_image_tag_and_logs(
        self, client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        resp = client.post(
            "/internal/docker/build",
            json=build_request_body(),
            headers=svc_token_header(service_minter),
        )
        body = resp.json()
        assert "image_tag" in body
        assert "logs" in body

    def test_run_returns_container_id_and_exit(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        resp = client.post(
            "/internal/docker/run-container",
            json=run_request_body(approval_token=token, approval_id=str(approval_id)),
            headers=svc_token_header(service_minter),
        )
        body = resp.json()
        assert "container_id" in body
        assert "exit_code" in body

    def test_stop_returns_stopped_true(
        self,
        client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        from tests.docker_proxy.helpers import insert_approval_with_token

        approval_id, token = insert_approval_with_token(db_session)
        resp = client.post(
            "/internal/docker/stop-container",
            json={"container_id": "ctr-1", "approval_token": token, "approval_id": str(approval_id)},
            headers=svc_token_header(service_minter),
        )
        assert resp.status_code == 200
        assert resp.json()["stopped"] is True


class TestServiceTokenMinterUnit:
    def test_short_secret_rejected(self) -> None:
        with pytest.raises(ValueError, match="32 bytes"):
            ServiceTokenMinter(secret=base64.b64encode(b"short").decode())

    def test_bad_b64_secret_rejected(self) -> None:
        with pytest.raises(Exception):  # noqa: B017, DTZ
            ServiceTokenMinter(secret="!!!not-base64!!!")

    def test_verify_rejects_garbage(self, service_minter: ServiceTokenMinter) -> None:
        with pytest.raises(ServiceTokenError):
            service_minter.verify("garbage", "api-gateway", "docker-proxy")

    def test_roundtrip(self, service_minter: ServiceTokenMinter) -> None:
        token = service_minter.mint(sender="builder-agent", audience="docker-proxy")
        claims = service_minter.verify(token, "builder-agent", "docker-proxy")
        assert claims.sender == "builder-agent"
        assert claims.audience == "docker-proxy"

    def test_uuid_helpers(self) -> None:
        assert uuid.UUID(str(uuid.uuid4())) is not None
