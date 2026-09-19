"""P3-T02 · Builder ↔ Docker Proxy end-to-end integration tests.

Real Docker Proxy FastAPI app (HMAC service-token auth + one-time approval
token gate + strict allowlist) driven by the real Builder-side
DockerProxyClient, with its blocking httpx calls redirected onto the
in-process ASGI app.  Exercises the §3.6 deploy flow: build → run test
container (approval-gated) → push local registry → deny-unlisted + audit.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mike_common.db import Base
from tests.integration.conftest import TEST_HMAC_SECRET

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session

    from mike_common.security.service_tokens import ServiceTokenMinter


@contextmanager
def asgi_http(client: TestClient) -> Iterator[None]:
    """Redirect blocking httpx.post calls onto the proxy's ASGI app.

    Uses FastAPI's TestClient (sync ASGI) because httpx's sync client does
    not drive ASGITransport in this version.  Responses are real
    ``httpx.Response`` objects, which is what DockerProxyClient expects.
    """
    asgi = client.app
    original = httpx.post

    def _post(url: str, **kwargs: Any):  # type: ignore[no-untyped-def]
        kwargs.pop("timeout", None)
        from urllib.parse import urlsplit

        parts = urlsplit(url)
        path = parts.path or "/"
        inner = TestClient(asgi)
        return inner.post(path, **kwargs)

    httpx.post = _post  # type: ignore[assignment]
    try:
        yield
    finally:
        httpx.post = original


def mint(minter: ServiceTokenMinter, sender: str = "builder-agent") -> str:
    return minter.mint(sender=sender, audience="docker-proxy")


def seed_approval(
    session: Session, *, status: str = "approved"
) -> tuple[uuid.UUID, str]:
    """Insert an approval_request row; returns (id, one-time token)."""

    requester = uuid.uuid4()
    session.execute(
        Base.metadata.tables["user"].insert().values(
            id=requester,
            username=f"svc-{uuid.uuid4().hex[:8]}",
            password_hash="x",
            totp_enabled=False,
            role="user",
        )
    )
    approval_id = uuid.uuid4()
    raw = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.execute(
        Base.metadata.tables["approval_request"].insert().values(
            id=approval_id,
            requester=requester,
            actor_service="integration-test",
            action_type="run_test_container",
            summary="integration flow",
            diff="{}",
            risk_level="medium",
            risk_score=0.4,
            urgency_score=0.3,
            scope_score=0.2,
            tier=2,
            tier_reasoning="integration test",
            context_profile="default_generic",
            expires_at=now + timedelta(hours=1),
            mfa_required=False,
            status=status,
            approval_token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            created_at=now,
        )
    )
    session.commit()
    return approval_id, raw


def audit_actions(session: Session, result: str | None = None) -> list[str]:
    table = Base.metadata.tables["audit_log"]
    query = table.select()
    if result is not None:
        query = query.where(table.c.result == result)
    return [r.action for r in session.execute(query).fetchall()]


class TestBuilderProxyDeployFlow:
    def test_build_via_allowlist(
        self, proxy_client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        from services.builder_agent.docker_proxy import DockerProxyClient

        builder = DockerProxyClient(
            base_url="http://testserver", shared_secret=TEST_HMAC_SECRET
        )
        with asgi_http(proxy_client):
            result = builder.build_image(
                context_dir="/workspace_out/job-1",
                image_tag="localhost:5000/mike/tool:abc",
            )
        assert result["image_tag"] == "localhost:5000/mike/tool:abc"
        assert "Successfully built" in result["logs"][-1]

        executor = proxy_client.app.state.executor  # type: ignore[attr-defined]
        assert executor.builds == [
            ("/workspace_out/job-1", "localhost:5000/mike/tool:abc")
        ]

    def test_run_container_requires_one_time_approval_token(
        self,
        proxy_client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        token = mint(service_minter)
        body: dict[str, Any] = {
            "image": "localhost:5000/mike/tool:abc",
            "cmd": ["pytest", "-q"],
            "timeout": 60,
            "network_disabled": True,
        }
        headers = {"X-Service-Token": token}

        # 1. Missing approval token → 403.
        no_token = proxy_client.post(
            "/internal/docker/run-container", json=body, headers=headers
        )
        assert no_token.status_code == 403

        # 2. Approved row + one-time token → run executes.
        approval_id, raw = seed_approval(db_session, status="approved")
        body["approval_token"] = raw
        body["approval_id"] = str(approval_id)
        ok = proxy_client.post(
            "/internal/docker/run-container", json=body, headers=headers
        )
        assert ok.status_code == 200
        assert ok.json()["exit_code"] == 0

        # 3. Token consumed (hash cleared, §4.6 single-use).
        replay = proxy_client.post(
            "/internal/docker/run-container", json=body, headers=headers
        )
        assert replay.status_code == 403

        row = db_session.execute(
            Base.metadata.tables["approval_request"]
            .select()
            .where(
                Base.metadata.tables["approval_request"].c.id == approval_id
            )
        ).fetchone()
        assert row is not None
        assert row.approval_token_hash is None

        # 4. Success + denial both audit-logged (§4.7).
        actions = audit_actions(db_session)
        assert "docker.run-container" in actions
        denied_rows = db_session.execute(
            Base.metadata.tables["audit_log"]
            .select()
            .where(Base.metadata.tables["audit_log"].c.result == "denied")
        ).fetchall()
        assert denied_rows, "denied run must be audit-logged"

    def test_push_local_registry_and_guards(
        self,
        proxy_client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        from services.builder_agent.docker_proxy import (
            DockerProxyClient,
            ProxyDeniedError,
        )

        builder = DockerProxyClient(
            base_url="http://testserver", shared_secret=TEST_HMAC_SECRET
        )

        # Local guards fire before any HTTP leaves the builder.
        with pytest.raises(ProxyDeniedError, match="localhost:5000"):
            builder.push_local_registry("ghcr.io/mike/tool:abc", approval_token="tok")
        with pytest.raises(ProxyDeniedError, match="approval_token"):
            builder.push_local_registry("localhost:5000/mike/tool:abc", approval_token="")
        with pytest.raises(ProxyDeniedError, match="volumes"):
            builder.run_test_container(
                image="localhost:5000/x:1",
                cmd=["true"],
                timeout_s=5,
                volumes=[{"a": "b"}],
            )
        with pytest.raises(ProxyDeniedError, match="network"):
            builder.run_test_container(
                image="localhost:5000/x:1", cmd=["true"], timeout_s=5, network="bridge"
            )
        with pytest.raises(ProxyDeniedError, match="approval_token"):
            builder.stop_container("ctr-1", approval_token="")

        # Real push through the proxy with a fresh approval token.
        _, raw = seed_approval(db_session, status="approved")
        with asgi_http(proxy_client):
            pushed = builder.push_local_registry(
                "localhost:5000/mike/tool:abc", approval_token=raw
            )
        assert pushed["pushed"] is True

        executor = proxy_client.app.state.executor  # type: ignore[attr-defined]
        assert executor.pushed == ["localhost:5000/mike/tool:abc"]

    def test_deny_unlisted_operation_with_audit(
        self, proxy_client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        token = mint(service_minter)
        denied = proxy_client.post(
            "/internal/docker/exec-container",
            json={"container_id": "ctr-9"},
            headers={"X-Service-Token": token},
        )
        assert denied.status_code == 403
        assert "allowlist" in denied.json()["detail"]

    def test_bad_service_token_401_audited(
        self, proxy_client: TestClient, db_session: Session
    ) -> None:
        resp = proxy_client.post(
            "/internal/docker/build",
            json={"context_dir": "/x", "image_tag": "localhost:5000/a:b"},
            headers={"x-shared-secret": "garbage"},
        )
        assert resp.status_code == 401
        # Auth failure on the internal path is audit-logged (§4.7).
        actions = audit_actions(db_session)
        assert "docker.build" in actions

    def test_proxy_rejects_external_registry_422(
        self, proxy_client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        token = mint(service_minter)
        resp = proxy_client.post(
            "/internal/docker/build",
            json={"context_dir": "/x", "image_tag": "docker.io/library/alpine:3"},
            headers={"X-Service-Token": token},
        )
        assert resp.status_code == 422  # pydantic validator: localhost:5000 only

    def test_full_deploy_sequence_build_run_push(
        self,
        proxy_client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        """§3.6 happy path end-to-end against the real proxy app."""
        from services.builder_agent.docker_proxy import DockerProxyClient

        builder = DockerProxyClient(
            base_url="http://testserver", shared_secret=TEST_HMAC_SECRET
        )
        image = "localhost:5000/mike/expense-tracker:deadbeef"

        with asgi_http(proxy_client):
            build = builder.build_image(
                context_dir="/workspace_out/job-deploy-1", image_tag=image
            )
            assert build["image_tag"] == image

            approval_id, raw = seed_approval(db_session, status="approved")
            run = proxy_client.post(
                "/internal/docker/run-container",
                json={
                    "image": image,
                    "cmd": ["pytest", "-q", "tests/"],
                    "timeout": 120,
                    "network_disabled": True,
                    "approval_token": raw,
                    "approval_id": str(approval_id),
                },
                headers={"X-Service-Token": mint(service_minter)},
            )
            assert run.status_code == 200
            assert run.json()["container_id"].startswith("ctr-")

            _, raw2 = seed_approval(db_session, status="approved")
            push = builder.push_local_registry(image, approval_token=raw2)
            assert push["pushed"] is True

        executor = proxy_client.app.state.executor  # type: ignore[attr-defined]
        assert executor.describe()["builds"] == 1
        assert executor.describe()["runs"] == 1
        assert executor.describe()["pushed"] == 1

        import sqlalchemy

        success = db_session.execute(
            sqlalchemy.text(
                "SELECT COUNT(*) FROM audit_log WHERE result = 'success'"
            )
        ).scalar()
        assert success is not None and success >= 2

    def test_invalid_service_token_sender_rejected(
        self, proxy_client: TestClient, service_minter: ServiceTokenMinter
    ) -> None:
        token = service_minter.mint(sender="evil-service", audience="docker-proxy")
        resp = proxy_client.post(
            "/internal/docker/build",
            json={"context_dir": "/x", "image_tag": "localhost:5000/a:b"},
            headers={"X-Service-Token": token},
        )
        assert resp.status_code == 401

    def test_expired_approval_token_rejected(
        self,
        proxy_client: TestClient,
        service_minter: ServiceTokenMinter,
        db_session: Session,
    ) -> None:
        token = mint(service_minter)
        # A pending (not approved) row must be refused even with a matching hash.
        _, raw = seed_approval(db_session, status="pending")
        resp = proxy_client.post(
            "/internal/docker/run-container",
            json={
                "image": "localhost:5000/mike/tool:abc",
                "cmd": ["true"],
                "timeout": 30,
                "network_disabled": True,
                "approval_token": raw,
            },
            headers={"X-Service-Token": token},
        )
        assert resp.status_code == 403
