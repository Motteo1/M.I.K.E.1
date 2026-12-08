"""§3.14 Agent Planner gateway surface.

``POST /api/v1/agent/plan`` decomposes a goal into a checkpointed plan and
persists it in ``agent_plan`` (status ``drafting``). Planning is deterministic
and offline (the rule-based decomposer); executing a plan remains
``agent_plan_execute`` — Tier 2+, approval-gated, human channel (§4.3) — so
this surface deliberately stops after planning.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1/agent",
    tags=["agent-planner"],
    dependencies=[Depends(get_current_user)],
)


class AgentPlanRequest(BaseModel):
    goal: str = Field(min_length=1)
    max_steps: int = Field(default=20, ge=1, le=100)
    allow_online_tools: bool = False


class AgentPlanResponse(BaseModel):
    plan_id: uuid.UUID
    title: str
    status: str
    overall_progress: int
    steps: list[dict[str, Any]]
    created_at: datetime
    allow_online_tools: bool = False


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


def _out(plan: Any, *, allow_online_tools: bool) -> AgentPlanResponse:
    return AgentPlanResponse(
        plan_id=plan.id,
        title=plan.title,
        status=plan.status,
        overall_progress=plan.overall_progress,
        steps=list(plan.plan_steps),
        created_at=plan.created_at or datetime.now(UTC),
        allow_online_tools=allow_online_tools,
    )


@router.post("/plan", status_code=201)
def create_plan(
    body: AgentPlanRequest,
    request: Request,
    user: CurrentUser,
) -> AgentPlanResponse:
    """Decompose a goal into a persisted, checkpointed plan (never executes)."""
    from services.agent_planner.db_repo import SqlPlanRepository
    from services.agent_planner.service import AgentPlannerError, PlannerService

    if not body.goal.strip():
        raise HTTPException(status_code=422, detail="goal must not be empty")
    session = _session(request)
    try:
        service = PlannerService(
            repo=SqlPlanRepository(session), max_steps=body.max_steps
        )
        try:
            plan = service.create_plan(
                user_id=_user_id(user), user_goal=body.goal
            )
        except AgentPlannerError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _out(plan, allow_online_tools=body.allow_online_tools)
    finally:
        session.close()


@router.get("/plans/{plan_id}")
def get_plan(
    plan_id: str,
    request: Request,
    user: CurrentUser,
) -> AgentPlanResponse:
    """Read one of the caller's own plans (404 otherwise)."""
    from services.agent_planner.db_repo import SqlPlanRepository
    from services.agent_planner.service import PlannerService, PlanNotFoundError

    try:
        plan_uuid = uuid.UUID(plan_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Plan not found") from exc
    session = _session(request)
    try:
        service = PlannerService(repo=SqlPlanRepository(session))
        try:
            plan = service.get_plan(plan_id=plan_uuid, user_id=_user_id(user))
        except PlanNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Plan not found") from exc
        return _out(plan, allow_online_tools=False)
    finally:
        session.close()


__all__ = ["AgentPlanRequest", "AgentPlanResponse", "router"]
