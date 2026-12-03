"""§3.19 Inbox Triage gateway surface (Phase 7, P7-T01; ARCHITECTURE.md §8.1).

``POST /api/v1/triage/run`` — the Principal's manual trigger for
``mike.inbox_triage``. JWT-scoped to the caller (ownership-scoped like every
other Phase 6/7 surface): processes only *their* unprocessed ``inbox_message``
rows, creates exactly one ``approval_batch`` of proposals (never a send, never
an auto-executed action), and returns the proposal cards for the UI.

The classification/drafting model is an injected seam (``triage_llm_fn`` on
``create_app``); without it the deterministic offline fallback answers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable


triage_router = APIRouter(
    prefix="/api/v1/triage",
    tags=["triage"],
    dependencies=[Depends(get_current_user)],
)


# ── Schemas (§3.19) ────────────────────────────────────────────────────────


class TriageRunRequest(BaseModel):
    """Body of POST /api/v1/triage/run; limit clamps to the batch cap (≤ 50)."""

    limit: int = Field(default=25, ge=1)

    @field_validator("limit")
    @classmethod
    def _clamp_to_batch_cap(cls, value: int) -> int:
        return min(value, 50)  # §8.1: engine batch cap


class TriageProposal(BaseModel):
    email_id: str
    classification: str
    labels: list[str]
    reply_draft: str | None = None
    tier: int
    action_type: str
    reasoning: str


class TriageRunResponse(BaseModel):
    run_id: str
    batch_id: str | None
    processed: int
    items: list[TriageProposal]
    batch_summary: str | None


# ── Helpers ────────────────────────────────────────────────────────────────


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    session = factory()
    return session.get_bind()


def _llm_seam(request: Request) -> Callable[[str], str] | None:
    return getattr(request.app.state, "triage_llm_fn", None)


# ── Route ──────────────────────────────────────────────────────────────────


@triage_router.post("/run")
def run_triage_endpoint(
    body: TriageRunRequest,
    request: Request,
    user: CurrentUser,
) -> TriageRunResponse:
    from services.outbox_inbox.triage import TriageError, run_triage

    owner_sub = user["sub"]
    try:
        result = run_triage(
            _db_engine(request),
            user_id=owner_sub,
            llm_draft_seam=_llm_seam(request),
            limit=body.limit,
        )
    except TriageError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return TriageRunResponse(
        run_id=result["run_id"],
        batch_id=result["batch_id"],
        processed=int(result["processed"]),
        items=[
            TriageProposal(
                email_id=str(item["email_id"]),
                classification=str(item["classification"]),
                labels=[str(label) for label in item["labels"]],
                reply_draft=item["reply_draft"],
                tier=int(item["tier"]),
                action_type=str(item["action_type"]),
                reasoning=str(item["reasoning"]),
            )
            for item in result["items"]
        ],
        batch_summary=result["batch_summary"],
    )


__all__ = ["TriageProposal", "TriageRunRequest", "TriageRunResponse", "triage_router"]
