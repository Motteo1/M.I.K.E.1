"""§3.23 Research gateway surface (Phase 7, P7-T05; ARCHITECTURE.md §8.5).

``POST /api/v1/research`` — on-demand only (never a cron, never another agent):
JWT-scoped, returns the memo + session id. Saving the memo to the Knowledge
Bank is a Tier 1 ``research_memo_save`` proposal that stays pending; the agent
never saves.

``GET /api/v1/research/sessions`` — the caller's own sessions, newest first.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

research_router = APIRouter(
    prefix="/api/v1/research",
    tags=["research"],
    dependencies=[Depends(get_current_user)],
)

MAX_SESSIONS = 50


class ResearchRequest(BaseModel):
    question: str = Field(min_length=8)
    propose_save: bool = True


class ResearchFinding(BaseModel):
    title: str
    url: str
    snippet: str
    justification: str
    source: str


class ResearchSession(BaseModel):
    session_id: str
    question: str
    memo_md: str
    findings: list[ResearchFinding]
    contradictions: list[dict[str, Any]]
    kb_refs: list[dict[str, str]]
    rounds: list[dict[str, Any]]
    offline: bool
    saved_kb_id: str | None = None
    approval_id: str | None = None


class ResearchSessionSummary(BaseModel):
    session_id: str
    question: str
    status: str
    approval_id: str | None = None
    saved_kb_id: str | None = None
    created_at: str | None = None


class ResearchSessions(BaseModel):
    sessions: list[ResearchSessionSummary]


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


@research_router.post("")
def run_research_endpoint(
    request: Request, user: CurrentUser, body: ResearchRequest
) -> ResearchSession:
    from services.research.agent import ResearchError, run_research

    search_fn = getattr(request.app.state, "research_search_fn", None)
    llm_fn = getattr(request.app.state, "research_llm_fn", None)
    try:
        result = run_research(
            _db_engine(request),
            user_id=user["sub"],
            question=body.question,
            search_fn=search_fn,
            llm_fn=llm_fn,
            propose_save=body.propose_save,
        )
    except ResearchError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ResearchSession(**result)


@research_router.get("/sessions")
def list_sessions_endpoint(request: Request, user: CurrentUser) -> ResearchSessions:
    from sqlalchemy import select

    from mike_common.db import Base

    table = Base.metadata.tables["research_session"]
    engine = _db_engine(request)
    with engine.connect() as conn:
        rows = conn.execute(
            select(table)
            .where(table.c.user_id == uuid.UUID(user["sub"]))
            .order_by(table.c.created_at.desc())
            .limit(MAX_SESSIONS)
        ).mappings().fetchall()
    return ResearchSessions(
        sessions=[
            ResearchSessionSummary(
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
    "ResearchFinding",
    "ResearchRequest",
    "ResearchSession",
    "ResearchSessions",
    "research_router",
]
