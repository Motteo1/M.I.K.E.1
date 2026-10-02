"""Tool recommendations gateway surface (P6-T07).

``GET /api/v1/tool-recommendations`` mines the signed-in user's own
signals — interest keywords, search queries, task titles — and returns
evidence-backed, build-ready suggestions, deduped against their
registered tools. Read-only by design: the endpoint returns data only.
Starting a job stays a separate, approval-gated action (§4.3), and with
no model wired in the heuristic engine still answers offline.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request

from services.tool_recommender import (
    MAX_LIMIT,
    SignalSet,
    ToolRecommender,
    rank_interests,
    rank_phrases,
)

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

recommendations_router = APIRouter(
    prefix="/api/v1/tool-recommendations",
    tags=["recommendations"],
    dependencies=[Depends(get_current_user)],
)


# ── helpers (gateway conventions, cf. routers/tasks.py) ──────────────────────


def _session(request: Request) -> Session:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory()


def _user_id(current_user: CurrentUser) -> uuid.UUID:
    raw = current_user.get("sub", "")
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Unknown principal") from exc


def _collect_signals(session: Session, uid: uuid.UUID) -> SignalSet:
    from sqlalchemy import select

    from mike_common.db import Base

    interests_tbl = Base.metadata.tables["interest_keyword"]
    searches_tbl = Base.metadata.tables["search_query"]
    tasks_tbl = Base.metadata.tables["task"]
    tools_tbl = Base.metadata.tables["registered_tool"]

    interests = rank_interests(
        [
            (str(row[0]), float(row[1]))
            for row in session.execute(
                select(interests_tbl.c.keyword, interests_tbl.c.weight).where(
                    interests_tbl.c.user_id == uid
                )
            ).fetchall()
        ]
    )
    searches = rank_phrases(
        [
            str(row[0])
            for row in session.execute(
                select(searches_tbl.c.query_text).where(searches_tbl.c.user_id == uid)
            ).fetchall()
        ]
    )
    task_terms = rank_phrases(
        [
            str(row[0])
            for row in session.execute(
                select(tasks_tbl.c.title).where(tasks_tbl.c.user_id == uid)
            ).fetchall()
        ]
    )
    tool_rows = session.execute(
        select(tools_tbl.c.name, tools_tbl.c.project_slug).where(
            tools_tbl.c.user_id == uid
        )
    ).fetchall()
    existing = tuple(sorted({str(row[0]) for row in tool_rows} | {str(row[1]) for row in tool_rows}))

    return SignalSet(
        interests=tuple(interests),
        searches=tuple(searches),
        task_terms=tuple(task_terms),
        existing_tools=existing,
    )


# ── GET /api/v1/tool-recommendations ────────────────────────────────────────


@recommendations_router.get("")
def recommend_tools(
    request: Request,
    current_user: CurrentUser,
    limit: int = 5,
) -> dict[str, Any]:
    """Evidence-backed tool suggestions from the caller's own signals."""
    session = _session(request)
    try:
        signals = _collect_signals(session, _user_id(current_user))
    finally:
        session.close()

    llm_fn: Callable[[str], str] | None = getattr(request.app.state, "tool_llm_fn", None)
    suggestions = ToolRecommender(llm_fn=llm_fn).recommend(signals)
    capped = max(1, min(limit, MAX_LIMIT))

    return {
        "items": [s.model_dump() for s in suggestions[:capped]],
        "engine": "llm" if llm_fn is not None else "heuristic",
        "signals": {
            "interests": len(signals.interests),
            "searches": len(signals.searches),
            "task_terms": len(signals.task_terms),
            "existing_tools": len(signals.existing_tools),
        },
    }
