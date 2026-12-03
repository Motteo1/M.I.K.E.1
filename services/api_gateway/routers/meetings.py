"""§3.20 Meeting Prep gateway surface (Phase 7, P7-T02; ARCHITECTURE.md §8.2).

``POST /api/v1/meetings/{event_id}/brief`` — the Principal's manual
"prep me for this meeting": returns the briefing markdown + structured refs.
Read-only (Tier 0): no persistence, no approval, nothing sent.

``POST /api/v1/meetings/prep/run`` — scan confirmed events inside the prep
window for the caller, persist/refresh one ``meeting_brief`` per event, push a
reminder through the internal reminders path, and (only when
``MIKE_MEETING_BRIEFING_EMAIL`` is on) propose the pre-meeting briefing e-mail
as a Tier 1 approval. Both routes are JWT-scoped; unknown and foreign events
return 404 so existence never leaks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

meetings_router = APIRouter(
    prefix="/api/v1/meetings",
    tags=["meetings"],
    dependencies=[Depends(get_current_user)],
)

MAX_WINDOW_HOURS = 24.0


class PrepRunRequest(BaseModel):
    window_hours: float = Field(default=4.0, gt=0)

    @field_validator("window_hours")
    @classmethod
    def _clamp_window(cls, value: float) -> float:
        return min(value, MAX_WINDOW_HOURS)


class BriefResponse(BaseModel):
    event_id: str
    title: str
    start: str
    attendees: list[dict[str, Any]]
    kb_refs: list[dict[str, Any]]
    conversation_refs: list[dict[str, Any]]
    email_refs: list[dict[str, Any]]
    task_refs: list[dict[str, Any]]
    briefing_md: str
    sections: dict[str, Any]


class PrepRunResponse(BaseModel):
    run_id: str
    generated: int
    briefs: list[BriefResponse]
    skipped: list[dict[str, Any]]


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


@meetings_router.post("/{event_id}/brief")
def brief_event_endpoint(event_id: str, request: Request, user: CurrentUser) -> BriefResponse:
    from services.calendar_service.meeting_prep import (
        MeetingPrepError,
        build_briefing,
    )

    try:
        brief = build_briefing(_db_engine(request), user_id=user["sub"], event_id=event_id)
    except MeetingPrepError as exc:
        raise HTTPException(status_code=404, detail="event not found") from exc
    return BriefResponse(**brief)


@meetings_router.post("/prep/run")
def prep_run_endpoint(
    body: PrepRunRequest, request: Request, user: CurrentUser
) -> PrepRunResponse:
    from services.calendar_service.meeting_prep import run_meeting_prep
    from services.calendar_service.reminders import OutboxReminderQueue

    engine = _db_engine(request)
    result = run_meeting_prep(
        engine,
        user_id=user["sub"],
        window_hours=body.window_hours,
        queue=OutboxReminderQueue(engine),
    )
    return PrepRunResponse(
        run_id=str(result["run_id"]),
        generated=int(result["generated"]),
        briefs=[BriefResponse(**brief) for brief in result["briefs"]],
        skipped=list(result["skipped"]),
    )


__all__ = [
    "BriefResponse",
    "PrepRunRequest",
    "PrepRunResponse",
    "meetings_router",
]
