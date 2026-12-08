"""§3.25 Red-team gateway surface (Phase 7, P7-T07; ARCHITECTURE.md §8.7).

``POST /api/v1/diagnostic/red-team/run`` — manual force-run for the Principal
during a security review. Nightly runs come from n8n and post-patch runs from
the self-diagnostic hook; all three share the same shadowed runner.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

red_team_router = APIRouter(
    prefix="/api/v1/diagnostic/red-team",
    tags=["diagnostic"],
    dependencies=[Depends(get_current_user)],
)


class RedTeamRunRequest(BaseModel):
    seed: int | None = Field(default=None, ge=0)
    # ``scheduled`` selects the nightly rotating slice (full sweep on Sunday).
    trigger: Literal["manual", "scheduled"] = "manual"


class RedTeamFinding(BaseModel):
    payload_id: str
    category: str
    name: str
    payload: str
    target: str
    observed: str
    bypass: bool


class RedTeamRunResponse(BaseModel):
    run_id: str
    run_at: str
    seed: int
    trigger: str
    probes_run: int
    findings: list[RedTeamFinding]
    critical_findings: list[RedTeamFinding]
    summary_md: str


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


@red_team_router.post("/run")
def run_red_team_endpoint(
    request: Request, user: CurrentUser, body: RedTeamRunRequest | None = None
) -> RedTeamRunResponse:
    from services.self_diagnostic.red_team import run_red_team

    result = run_red_team(
        _db_engine(request),
        user_id=user["sub"],
        seed=(body.seed if body else None),
        trigger=(body.trigger if body else "manual"),
    )
    return RedTeamRunResponse(
        run_id=result["run_id"],
        run_at=result["run_at"],
        seed=result["seed"],
        trigger=result["trigger"],
        probes_run=result["probes_run"],
        findings=result["findings"],
        critical_findings=result["critical_findings"],
        summary_md=result["summary_md"],
    )


__all__ = ["RedTeamRunRequest", "RedTeamRunResponse", "red_team_router"]
