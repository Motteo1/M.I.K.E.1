"""§3.6 Builder gateway surface: admit a job, read its status.

``POST /api/v1/builder/request`` runs the deterministic Dimension Analyzer and
persists a ``queued`` ``builder_job`` row (risk/urgency/scope + scope
breakdown). ``GET /api/v1/builder/jobs/{id}`` reads that row back in the §3.6
status shape, which is what the n8n poll loop consumes.

Execution itself (generate → test → lint → stage → deploy) stays with the
builder pipeline (`JobOrchestrator`) — deploys are approval-gated (§4.3), so
this surface only admits and reports.
"""

from __future__ import annotations

import os
import uuid
from typing import TYPE_CHECKING, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1/builder",
    tags=["builder"],
    dependencies=[Depends(get_current_user)],
)

DEFAULT_STAGING_ROOT = "/workspace_in"


class BuilderRequest(BaseModel):
    command: str
    project_name: str
    urgency: Literal["low", "medium", "high", "critical"] | None = None


class BuilderJobResponse(BaseModel):
    job_id: uuid.UUID
    tool_id: uuid.UUID | None = None
    project_name: str = ""
    staging_dir: str = ""
    status: str
    progress_pct: int
    current_stage: str
    risk_score: float
    urgency_score: float
    scope_score: float
    scope_breakdown: dict[str, Any]
    tests_passed: bool | None = None
    lint_passed: bool | None = None
    files_count: int = 0
    image_tag: str | None = None
    approval_id: uuid.UUID | None = None
    logs: list[str] = []


def _session(request: Request) -> Session:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory()


def _user_id(user: CurrentUser) -> uuid.UUID:
    try:
        return uuid.UUID(user.get("sub", ""))
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Unknown principal") from exc


def _status_out(row: dict[str, Any]) -> BuilderJobResponse:
    status = str(row.get("status") or "queued")
    progress = 100 if status in {"completed", "deployed"} else 0
    build_log = row.get("build_log")
    return BuilderJobResponse(
        job_id=row["job_id"],
        tool_id=row.get("tool_id"),
        project_name=str(row.get("project_name") or ""),
        staging_dir=str(row.get("staging_dir") or ""),
        status=status,
        progress_pct=progress,
        current_stage=status,
        risk_score=float(row.get("risk_score") or 0.0),
        urgency_score=float(row.get("urgency_score") or 0.0),
        scope_score=float(row.get("scope_score") or 0.0),
        scope_breakdown=dict(row.get("scope_breakdown") or {}),
        tests_passed=row.get("tests_passed"),
        lint_passed=row.get("lint_passed"),
        files_count=len(row.get("diff_manifest") or {}),
        approval_id=row.get("approval_id"),
        logs=str(build_log).splitlines() if build_log else [],
    )


@router.post("/request", status_code=202)
def request_build(
    body: BuilderRequest,
    request: Request,
    user: CurrentUser,
) -> BuilderJobResponse:
    """Admit a build request as a durable ``queued`` builder job."""
    from services.builder_agent.analyzer import DimensionAnalyzer
    from services.builder_agent.job_repo import create_builder_job

    if not body.command.strip() or not body.project_name.strip():
        raise HTTPException(
            status_code=422, detail="command and project_name must not be empty"
        )
    analysis = DimensionAnalyzer().analyze(
        body.command, body.project_name, urgency=body.urgency
    )
    job_id = uuid.uuid4()
    root = os.environ.get("MIKE_BUILDER_STAGING_ROOT", DEFAULT_STAGING_ROOT).rstrip("/")
    staging_dir = f"{root}/{body.project_name}-{job_id.hex[:8]}"
    session = _session(request)
    try:
        engine = cast("Engine", session.get_bind())
        row = create_builder_job(
            engine,
            job_id=job_id,
            user_id=_user_id(user),
            command_text=body.command,
            project_name=body.project_name,
            staging_dir=staging_dir,
            risk_score=analysis.risk_score,
            urgency_score=analysis.urgency_score,
            scope_score=analysis.scope_score,
            scope_breakdown=analysis.scope_breakdown.to_dict(),
        )
        row.update(
            {
                "tool_id": None,
                "project_name": body.project_name,
                "staging_dir": staging_dir,
                "risk_score": analysis.risk_score,
                "urgency_score": analysis.urgency_score,
                "scope_score": analysis.scope_score,
                "scope_breakdown": analysis.scope_breakdown.to_dict(),
            }
        )
        return _status_out(row)

    finally:
        session.close()


@router.get("/jobs")
def list_jobs(
    request: Request,
    user: CurrentUser,
    status: str | None = None,
    limit: int = 20,
) -> list[BuilderJobResponse]:
    """Newest-first jobs, optionally ``?status=deployed`` (n8n trigger feed)."""
    from services.builder_agent.job_repo import list_builder_jobs

    session = _session(request)
    try:
        rows = list_builder_jobs(
            cast("Engine", session.get_bind()),
            user_id=_user_id(user),
            status=status,
            limit=limit,
        )
    finally:
        session.close()
    return [_status_out(row) for row in rows]


@router.get("/jobs/{job_id}")
def get_job(
    job_id: str, request: Request, user: CurrentUser
) -> BuilderJobResponse:
    """Read one builder job back in the §3.6 status shape."""
    from services.builder_agent.job_repo import get_builder_job

    try:
        job_uuid = uuid.UUID(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Builder job not found") from exc
    session = _session(request)
    try:
        row = get_builder_job(cast("Engine", session.get_bind()), job_uuid)
    finally:
        session.close()
    if row is None or row.get("user_id") != _user_id(user):
        raise HTTPException(status_code=404, detail="Builder job not found")
    return _status_out(row)


__all__ = ["BuilderJobResponse", "BuilderRequest", "router"]
