"""Docker Proxy API app factory (P2-T08).

Strict allowlist per ARCHITECTURE.md §4.5:

    ✓ POST /internal/docker/build                (localhost:5000 registry only)
    ✓ POST /internal/docker/run-container        (approval_token; no volumes/network)
    ✓ POST /internal/docker/stop-container       (approval_token)
    ✓ POST /internal/docker/push-local-registry  (approval_token; localhost:5000)
    ✗ everything else → 403 + audit_log row

All requests (allowed or denied) write to the immutable ``audit_log``.
"""

from __future__ import annotations

import contextlib
import json
import uuid
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from .deps import (
    SessionFactory,
    get_db_session_factory,
    require_approval_token,
    require_service_token,
)

if TYPE_CHECKING:
    from .executor import DockerExecutor

_LOCAL_REGISTRY_PREFIX = "localhost:5000/"


# ── Request models ────────────────────────────────────────────────────────────


class BuildRequest(BaseModel):
    context_dir: str = Field(min_length=1, max_length=512)
    image_tag: str = Field(min_length=1, max_length=255)

    @field_validator("image_tag")
    @classmethod
    def _registry_must_be_local(cls, v: str) -> str:
        if not v.startswith(_LOCAL_REGISTRY_PREFIX):
            raise ValueError("image_tag must use the localhost:5000 registry")
        return v


class RunContainerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # volumes/network keys → 422

    image: str = Field(min_length=1, max_length=255)
    cmd: list[str] = Field(min_length=1, max_length=64)
    timeout: float = Field(gt=0, le=3600)
    network_disabled: bool = True
    approval_token: str | None = None
    approval_id: str | None = None

    @field_validator("image")
    @classmethod
    def _image_must_be_local(cls, v: str) -> str:
        if not v.startswith(_LOCAL_REGISTRY_PREFIX):
            raise ValueError("image must use the localhost:5000 registry")
        return v

    @field_validator("network_disabled")
    @classmethod
    def _network_must_be_disabled(cls, v: bool) -> bool:
        if not v:
            raise ValueError("network_disabled must be true (sandbox has no network)")
        return v


class StopContainerRequest(BaseModel):
    container_id: str = Field(min_length=1, max_length=128)
    approval_token: str | None = None
    approval_id: str | None = None


class PushLocalRegistryRequest(BaseModel):
    image_tag: str = Field(min_length=1, max_length=255)
    approval_token: str | None = None
    approval_id: str | None = None

    @field_validator("image_tag")
    @classmethod
    def _registry_must_be_local(cls, v: str) -> str:
        if not v.startswith(_LOCAL_REGISTRY_PREFIX):
            raise ValueError("image_tag must use the localhost:5000 registry")
        return v


# ── Audit helper ──────────────────────────────────────────────────────────────


def _audit(
    session_factory: SessionFactory,
    *,
    actor: str,
    action: str,
    target: str,
    result: str,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append an audit_log row (INSERT-only, §4.7)."""
    session = session_factory()
    try:
        session.execute(
            text(
                "INSERT INTO audit_log (id, timestamp, actor, actor_type, action, "
                "target, metadata, ip_address, request_id, result) "
                "VALUES (:id, CURRENT_TIMESTAMP, :actor, :actor_type, :action, "
                ":target, :metadata, :ip_address, :request_id, :result)"
            ),
            {
                "id": str(uuid.uuid4()),
                "actor": actor,
                "actor_type": "service",
                "action": action,
                "target": target,
                "metadata": json.dumps(metadata or {}),
                "ip_address": None,
                "request_id": str(uuid.uuid4()),
                "result": result,
            },
        )
        session.commit()
    finally:
        session.close()


# ── App factory ───────────────────────────────────────────────────────────────


def create_app(
    *,
    db_session_factory: SessionFactory,
    service_minter: Any,
    executor: DockerExecutor,
) -> FastAPI:
    app = FastAPI(title="Docker Proxy API", docs_url=None, redoc_url=None)
    app.state.db_session_factory = db_session_factory
    app.state.service_minter = service_minter
    app.state.executor = executor

    def _executor_dep(request: Request) -> DockerExecutor:
        executor: DockerExecutor = request.app.state.executor
        return executor

    @app.exception_handler(HTTPException)
    async def _audit_denied(request: Request, exc: HTTPException) -> JSONResponse:
        """Auth/gate denials on /internal/docker/* are audit-logged (§4.7)."""
        path = request.url.path
        if path.startswith("/internal/docker/") and exc.status_code in (401, 403):
            op = path.rsplit("/", 1)[-1] or "unknown"
            with contextlib.suppress(Exception):  # audit must not mask the error
                _audit(
                    app.state.db_session_factory,
                    actor="unknown",
                    action=f"docker.{op}",
                    target=path,
                    result="denied",
                    metadata={"status": exc.status_code, "reason": exc.detail},
                )
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    # ── 1) POST /internal/docker/build (no approval needed) ────────────────

    @app.post("/internal/docker/build")
    def build(
        body: BuildRequest,
        sender: str = Depends(require_service_token),
        session_factory: SessionFactory = Depends(get_db_session_factory),
        execr: DockerExecutor = Depends(_executor_dep),
    ) -> dict[str, Any]:
        outcome = execr.build(body.context_dir, body.image_tag)
        result = "success" if outcome.success else "failure"
        _audit(
            session_factory,
            actor=sender,
            action="docker.build",
            target=body.image_tag,
            result=result,
            metadata={"context_dir": body.context_dir},
        )
        if not outcome.success:
            raise HTTPException(status_code=500, detail="image build failed")
        return {"image_tag": outcome.image_tag, "logs": outcome.logs}

    # ── 2) POST /internal/docker/run-container (approval_token required) ───

    @app.post("/internal/docker/run-container")
    def run_container(
        request: Request,
        body: RunContainerRequest,
        sender: str = Depends(require_service_token),
        session_factory: SessionFactory = Depends(get_db_session_factory),
        execr: DockerExecutor = Depends(_executor_dep),
    ) -> dict[str, Any]:
        require_approval_token(
            request,
            session_factory,
            approval_token=body.approval_token,
            approval_id=body.approval_id,
        )
        outcome = execr.run(body.image, body.cmd, body.timeout)
        _audit(
            session_factory,
            actor=sender,
            action="docker.run-container",
            target=body.image,
            result="success",
            metadata={"container_id": outcome.container_id, "cmd": body.cmd},
        )
        return {
            "container_id": outcome.container_id,
            "exit_code": outcome.exit_code,
            "logs": outcome.logs,
        }

    # ── 3) POST /internal/docker/stop-container (approval_token required) ──

    @app.post("/internal/docker/stop-container")
    def stop_container(
        request: Request,
        body: StopContainerRequest,
        sender: str = Depends(require_service_token),
        session_factory: SessionFactory = Depends(get_db_session_factory),
        execr: DockerExecutor = Depends(_executor_dep),
    ) -> dict[str, Any]:
        require_approval_token(
            request,
            session_factory,
            approval_token=body.approval_token,
            approval_id=body.approval_id,
        )
        stopped = execr.stop(body.container_id)
        _audit(
            session_factory,
            actor=sender,
            action="docker.stop-container",
            target=body.container_id,
            result="success" if stopped else "failure",
            metadata={"container_id": body.container_id},
        )
        return {"stopped": stopped}

    # ── 4) POST /internal/docker/push-local-registry (approval_token req.) ─

    @app.post("/internal/docker/push-local-registry")
    def push_local_registry(
        request: Request,
        body: PushLocalRegistryRequest,
        sender: str = Depends(require_service_token),
        session_factory: SessionFactory = Depends(get_db_session_factory),
        execr: DockerExecutor = Depends(_executor_dep),
    ) -> dict[str, Any]:
        require_approval_token(
            request,
            session_factory,
            approval_token=body.approval_token,
            approval_id=body.approval_id,
        )
        pushed = execr.push(body.image_tag)
        _audit(
            session_factory,
            actor=sender,
            action="docker.push-local-registry",
            target=body.image_tag,
            result="success" if pushed else "failure",
            metadata={"image_tag": body.image_tag},
        )
        return {"pushed": pushed}

    # ── catch-all: anything under /internal/docker/ not above → 403 ────────

    @app.post("/internal/docker/{op:path}")
    def deny_unlisted(
        request: Request,
        op: str,
        sender: str = Depends(require_service_token),
        session_factory: SessionFactory = Depends(get_db_session_factory),
    ) -> JSONResponse:
        _ = op
        _audit(
            session_factory,
            actor=sender,
            action=f"docker.{op}",
            target=request.url.path,
            result="denied",
            metadata={"reason": "not on allowlist"},
        )
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": "Operation not on Docker Proxy allowlist"},
        )

    # ── health ──────────────────────────────────────────────────────────────

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "docker-proxy"}

    return app
