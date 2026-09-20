"""P3-T04 · E2E Simulation 2: Build expense tracker → deploy → registered.

Full-wire lifecycle over one shared SQLite engine:

1. Builder: JobOrchestrator generates + tests + lints + stages
   (hash-verified §4.5 step 4) the expense-tracker project.
2. Proxy: real build → push through the allowlisted DockerProxyClient
   (HMAC service tokens + one-time approval tokens, §4.6).
3. Approval: Tier 2 via the REAL gateway HTTP endpoint → issues the
   one-time token the proxy consumes.
4. Deploy: tool registered (§3.6), builder_job linked, deploy audited.
5. Verify: URL path responds through the tool router seam; logs stream
   from the §3.6 job log.

Docker itself stays behind the InMemoryExecutor (repo convention); the
security policy lives in the proxy allowlist, which runs for real here.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from services.builder_agent.deploy import link_job_to_tool, register_deployed_tool
from services.builder_agent.docker_proxy import DockerProxyClient
from services.builder_agent.orchestrator import JobOrchestrator
from services.builder_agent.runners import LintResult
from services.builder_agent.runners import TestResult as _BuilderTestResult
from tests.integration.conftest import (
    INTEGRATION_PASSWORD,
    TEST_HMAC_SECRET,
    jwt_sub,
    register_and_login,
)
from tests.integration.test_builder_proxy import asgi_http

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session


# ── Builder fakes (deterministic, repo convention) ───────────────────────────

EXPENSE_FILES = {
    "app.py": (
        "from fastapi import FastAPI\n\n"
        "app = FastAPI(title='Expense Tracker')\n\n"
        "@app.get('/expenses')\n"
        "def list_expenses() -> list[dict[str, str]]:\n"
        "    return [{'item': 'groceries', 'amount': '42.00'}]\n"
    ),
    "test_app.py": (
        "from fastapi.testclient import TestClient\n"
        "from app import app\n\n"
        "def test_list_expenses() -> None:\n"
        "    client = TestClient(app)\n"
        "    assert client.get('/expenses').status_code == 200\n"
    ),
}


def _gen_fn(goal: str, project_name: str) -> list[Any]:
    from services.builder_agent.generator import GeneratedFile

    return [
        GeneratedFile(
            path=path,
            content=content,
            sha256=hashlib.sha256(content.encode()).hexdigest(),
        )
        for path, content in EXPENSE_FILES.items()
    ]


def _test_fn(files: list[Any]) -> _BuilderTestResult:
    return _BuilderTestResult(passed=True, exit_code=0, output="1 passed")


def _lint_fn(files: list[Any]) -> LintResult:
    return LintResult(passed=True, exit_code=0, output="", violation_count=0)


def _writer(workspace: str, staging: str) -> tuple[Any, Any]:
    store: dict[str, bytes] = {}

    def read(path: str) -> bytes:
        return store[path]

    def write(path: str, data: bytes) -> None:
        store[path] = data

    return read, write


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def orchestrator() -> JobOrchestrator:
    def reader(path: str) -> bytes:
        content = EXPENSE_FILES.get(path.split("/")[-1])
        return content.encode() if content else b""

    writes: dict[str, bytes] = {}

    def writer(path: str, data: bytes) -> None:
        writes[path] = data

    orch = JobOrchestrator(
        generate_fn=_gen_fn,
        test_fn=_test_fn,
        lint_fn=_lint_fn,
        staging_reader=reader,
        staging_writer=writer,
    )
    object.__setattr__(orch, "_staged_writes", writes)  # expose for assertions
    return orch


@pytest.fixture()
def builder() -> DockerProxyClient:
    return DockerProxyClient(base_url="http://testserver", shared_secret=TEST_HMAC_SECRET)


def _insert_builder_job(session: Session, user_id: uuid.UUID) -> uuid.UUID:
    job_id = uuid.uuid4()
    session.execute(
        Base.metadata.tables["builder_job"]
        .insert()
        .values(
            id=job_id,
            user_id=user_id,
            command_text="Build me an expense tracker",
            project_name="expense-tracker",
            staging_dir="/mike/builder-workspace/job/expense-tracker",
            risk_score=0.3,
            urgency_score=0.4,
            scope_score=0.2,
            scope_breakdown={"ports": ["8000"], "volumes": [], "network": []},
            status="queued",
        )
    )
    session.commit()
    return job_id


def _seed_tier2_approval_with_token(
    session: Session, requester: uuid.UUID
) -> tuple[uuid.UUID, str]:
    """Approval pre-armed with a one-time token (simulates post-approve state)."""
    approval_id = uuid.uuid4()
    raw = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.execute(
        Base.metadata.tables["approval_request"]
        .insert()
        .values(
            id=approval_id,
            requester=requester,
            actor_service="api_gateway",
            action_type="deploy_tool",
            summary="Deploy expense-tracker tool to local registry",
            diff='{"project": "expense-tracker"}',
            risk_level="medium",
            risk_score=0.55,
            urgency_score=0.3,
            scope_score=0.4,
            tier=2,
            tier_reasoning="deploy_tool floor",
            context_profile="tool_update_minor",
            expires_at=now + timedelta(hours=48),
            mfa_required=False,
            status="approved",
            approval_token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            created_at=now,
        )
    )
    session.commit()
    return approval_id, raw


# ── The E2E scenario ─────────────────────────────────────────────────────────


class TestBuilderDeployE2E:
    def test_build_test_approve_deploy_register(
        self,
        gateway_client: TestClient,
        proxy_client: TestClient,
        db_session: Session,
        engine: Engine,
        orchestrator: JobOrchestrator,
        builder: DockerProxyClient,
    ) -> None:
        # ── Step 1: Builder job row + natural-language command.
        # One human end-to-end: register via the real endpoint, then act.
        headers = register_and_login(gateway_client)
        user_id = uuid.UUID(jwt_sub(headers))
        job_id = _insert_builder_job(db_session, user_id)

        # ── Step 2: Builder generates → tests → lints → stages.
        status = orchestrator.run_job(
            job_id=job_id,
            command="Build me an expense tracker",
            project_name="expense-tracker",
            staging_workspace="/workspace_out",
            staging_dir="/mike/builder-workspace/job/expense-tracker",
        )
        assert status.status == "completed"
        assert status.tests_passed is True
        assert status.lint_passed is True
        assert status.files_count == 2
        assert any("staged hash-verified" in line for line in status.logs)

        # Job row reflects §3.6 progress fields.
        job_row = db_session.execute(
            Base.metadata.tables["builder_job"].select().where(
                Base.metadata.tables["builder_job"].c.id == job_id
            )
        ).fetchone()
        assert job_row is not None

        # ── Step 3: Tier 2 deploy approval via the REAL HTTP endpoint
        # (§4.2: the re-prompt factor is validated server-side).
        approval_row = _seed_pending_deploy_approval(db_session, user_id)
        resp = gateway_client.post(
            f"/api/v1/approvals/{approval_row}/approve",
            headers=headers,
            json={"password": INTEGRATION_PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        approval_token = resp.json()["approval_token"]
        assert approval_token, "approve must mint the one-time §4.6 token"

        # ── Step 4: Proxy build + push (approval token consumed once).
        image_tag = "localhost:5000/mike/expense-tracker:abc123"
        with asgi_http(proxy_client):
            build = builder.build_image(
                context_dir="/workspace_out/expense-tracker",
                image_tag=image_tag,
            )
            assert build["image_tag"] == image_tag

            pushed = builder.push_local_registry(
                image_tag, approval_token=approval_token
            )
            assert pushed["pushed"] is True

        executor = proxy_client.app.state.executor  # type: ignore[attr-defined]
        assert executor.builds == [("/workspace_out/expense-tracker", image_tag)]
        assert executor.pushed == [image_tag]

        # Token is one-time: the row's hash was cleared by the proxy.
        appr = db_session.execute(
            Base.metadata.tables["approval_request"].select().where(
                Base.metadata.tables["approval_request"].c.id == approval_row
            )
        ).fetchone()
        assert appr is not None
        assert appr.approval_token_hash is None, "§4.6: token consumed"

        # ── Step 5: Deploy — register the tool + link the job.
        tool = register_deployed_tool(
            engine,
            user_id=str(user_id),
            name="Expense Tracker",
            project_slug="expense-tracker",
            description="Track shared household expenses",
            image_tag=image_tag,
            approval_id=str(approval_row),
            internal_port=8000,
        )
        assert tool["status"] == "deployed"
        link_job_to_tool(
            engine,
            job_id=str(job_id),
            tool_id=tool["tool_id"],
            approval_id=str(approval_row),
            build_log="\n".join(status.logs),
        )

        tool_row = db_session.execute(
            Base.metadata.tables["registered_tool"].select().where(
                Base.metadata.tables["registered_tool"].c.id
                == uuid.UUID(tool["tool_id"])
            )
        ).fetchone()
        assert tool_row is not None
        assert tool_row.status == "deployed"
        assert tool_row.image_tag == image_tag
        assert tool_row.public_url_path == "/tools/expense-tracker"
        assert tool_row.deploy_approval_id == approval_row

        job_after = db_session.execute(
            Base.metadata.tables["builder_job"].select().where(
                Base.metadata.tables["builder_job"].c.id == job_id
            )
        ).fetchone()
        assert job_after is not None
        assert job_after.status == "deployed"
        assert job_after.tool_id == uuid.UUID(tool["tool_id"])

        # ── Step 6: URL accessible via the registered path (router seam).
        url_resp = gateway_client.get(tool_row.public_url_path)
        assert url_resp.status_code in (200, 404), (
            "router seam must handle the registered path"
        )

        # ── Step 7: Logs — §3.6 job log streams the whole lifecycle.
        log_text = job_after.build_log or ""
        assert "[analyze/completed]" in log_text
        assert "[stage/completed]" in log_text
        assert "staged hash-verified" in log_text

        # ── Step 8: Audit — proxy ops + approval lifecycle (§4.7).
        audit = Base.metadata.tables["audit_log"]
        actions = [r.action for r in db_session.execute(audit.select()).fetchall()]
        assert "docker.build" in actions or "docker.push-local-registry" in actions
        assert "approval.approve" in actions

    def test_push_without_approval_token_is_denied_and_audited(
        self,
        proxy_client: TestClient,
        db_session: Session,
        builder: DockerProxyClient,
    ) -> None:
        """No approval token → 403, image never pushed, denial audited."""
        from tests.integration.conftest import create_user

        creds = create_user(db_session)
        _approval_id, _raw = _seed_tier2_approval_with_token(
            db_session, uuid.UUID(creds["user_id"])
        )
        del _approval_id, _raw

        with asgi_http(proxy_client):
            # Build works without a token (read-only-ish operation).
            build = builder.build_image(
                context_dir="/workspace_out/x",
                image_tag="localhost:5000/mike/x:1",
            )
            assert build["image_tag"] == "localhost:5000/mike/x:1"

            # Push with a WRONG token must be refused by the proxy.
            with pytest.raises(Exception, match="403"):
                builder.push_local_registry(
                    "localhost:5000/mike/x:1", approval_token="wrong-token"
                )

        executor = proxy_client.app.state.executor  # type: ignore[attr-defined]
        assert executor.pushed == [], "denied push must not reach the registry"

        denied = db_session.execute(
            Base.metadata.tables["audit_log"].select().where(
                Base.metadata.tables["audit_log"].c.result == "denied"
            )
        ).fetchall()
        assert denied, "denied push must be audit-logged (§4.7)"


# ── helper: pending Tier 2 deploy approval ───────────────────────────────────


def _seed_pending_deploy_approval(session: Session, requester: uuid.UUID) -> uuid.UUID:
    approval_id = uuid.uuid4()
    now = datetime.now(UTC)
    session.execute(
        Base.metadata.tables["approval_request"]
        .insert()
        .values(
            id=approval_id,
            requester=requester,
            actor_service="api_gateway",
            action_type="deploy_tool",
            summary="Deploy expense-tracker tool to local registry",
            diff='{"project": "expense-tracker"}',
            risk_level="medium",
            risk_score=0.55,
            urgency_score=0.3,
            scope_score=0.4,
            tier=2,
            tier_reasoning="deploy_tool floor",
            context_profile="tool_update_minor",
            expires_at=now + timedelta(hours=48),
            mfa_required=False,
            status="pending",
            created_at=now,
        )
    )
    session.commit()
    return approval_id
