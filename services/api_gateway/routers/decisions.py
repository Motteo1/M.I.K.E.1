"""§3.24 Decision gateway surface (Phase 7, P7-T06; ARCHITECTURE.md §8.6).

``POST /api/v1/decisions`` — on-demand only (never a cron, never another
agent): JWT-scoped. Returns the non-directive memo built from four local
evidence sources. Saving the memo is a Tier 1 ``decision_memo_save`` proposal
that stays pending; no task, calendar or email proposal is ever created.

``GET /api/v1/decisions/sessions`` — the caller's own sessions, newest first.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

decisions_router = APIRouter(
    prefix="/api/v1/decisions",
    tags=["decisions"],
    dependencies=[Depends(get_current_user)],
)

MAX_SESSIONS = 50


class DecisionRequest(BaseModel):
    question: str = Field(min_length=8)
    options: list[str] | None = None
    want_perspective: bool = False
    propose_save: bool = True


class DecisionSession(BaseModel):
    session_id: str
    question: str
    options: list[str]
    evidence: dict[str, Any]
    gaps: list[str]
    memo_md: str
    perspective: str | None = None
    saved_kb_id: str | None = None
    approval_id: str | None = None


class DecisionSessionSummary(BaseModel):
    session_id: str
    question: str
    status: str
    approval_id: str | None = None
    saved_kb_id: str | None = None
    created_at: str | None = None


class DecisionSessions(BaseModel):
    sessions: list[DecisionSessionSummary]


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


@decisions_router.post("")
def run_decision_endpoint(
    request: Request, user: CurrentUser, body: DecisionRequest
) -> DecisionSession:
    from services.decision_support.agent import DecisionError, run_decision_support

    try:
        result = run_decision_support(
            _db_engine(request),
            user_id=user["sub"],
            question=body.question,
            options=body.options,
            llm_fn=getattr(request.app.state, "decision_llm_fn", None),
            want_perspective=body.want_perspective,
            propose_save=body.propose_save,
        )
    except DecisionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DecisionSession(**result)


@decisions_router.get("/sessions")
def list_decision_sessions(request: Request, user: CurrentUser) -> DecisionSessions:
    from sqlalchemy import select

    from mike_common.db import Base

    table = Base.metadata.tables["decision_session"]
    engine = _db_engine(request)
    with engine.connect() as conn:
        rows = conn.execute(
            select(table)
            .where(table.c.user_id == uuid.UUID(user["sub"]))
            .order_by(table.c.created_at.desc())
            .limit(MAX_SESSIONS)
        ).mappings().fetchall()
    return DecisionSessions(
        sessions=[
            DecisionSessionSummary(
                session_id=str(row["id"]),
                question=str(row["question"]),
                status=str(row["status"]),
                approval_id=str(row["approval_id"]) if row["approval_id"] else None,
                saved_kb_id=str(row["saved_kb_id"]) if row["saved_kb_id"] else None,
                created_at=row["created_at"].isoformat() if row["created_at"] else None,
            )
            for row in rows
        ]
    )


__all__ = [
    "DecisionRequest",
    "DecisionSession",
    "DecisionSessions",
    "decisions_router",
]
