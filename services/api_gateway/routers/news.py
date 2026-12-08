"""§3.15 read-only surface: scored news for the digest workflows.

``GET /api/v1/news?from=-7d&min_score=0.6`` returns the rows the
search/scoring pipeline already stored for this user. The gateway derives no
new state; the window and score are just filters. The response carries
``items`` (the digest reads it) and the union of ``matched_keywords`` (the
interest analyzer ranks it).
"""

from __future__ import annotations

import uuid
from datetime import datetime  # noqa: TC003 - pydantic resolves this annotation
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func

from ..dependencies import CurrentUser, get_current_user
from .windows import parse_point

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1",
    tags=["digests"],
    dependencies=[Depends(get_current_user)],
)


class NewsItemOut(BaseModel):
    id: uuid.UUID
    title: str
    url: str
    summary: str | None = None
    source: str
    relevance_score: float
    matched_keywords: list[str] = []
    is_breakthrough: bool = False
    published_at: datetime | None = None
    fetched_at: datetime | None = None


class NewsFeed(BaseModel):
    items: list[NewsItemOut]
    matched_keywords: list[str] = []
    count: int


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


@router.get("/news", response_model=NewsFeed)
def list_news(
    request: Request,
    user: CurrentUser,
    from_: str = Query("-7d", alias="from"),
    min_score: float = Query(0.0, ge=0.0, le=1.0),
    limit: int = Query(50, ge=1, le=200),
) -> NewsFeed:
    """Scored news inside the requested window, newest first."""
    from mike_common.db import Base

    try:
        since = parse_point(from_)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    table = Base.metadata.tables["news_item"]
    session = _session(request)
    try:
        rows = session.execute(
            table.select()
            .where(table.c.user_id == _user_id(user))
            .where(func.coalesce(table.c.published_at, table.c.fetched_at) >= since)
            .where(table.c.relevance_score >= min_score)
            .order_by(func.coalesce(table.c.published_at, table.c.fetched_at).desc())
            .limit(limit)
        ).fetchall()
    finally:
        session.close()

    items = [
        NewsItemOut(
            id=row.id,
            title=row.title,
            url=row.url,
            summary=row.summary,
            source=row.source,
            relevance_score=float(row.relevance_score),
            matched_keywords=list(row.matched_keywords or []),
            is_breakthrough=bool(row.is_breakthrough),
            published_at=row.published_at,
            fetched_at=row.fetched_at,
        )
        for row in rows
    ]
    union: list[str] = []
    for item in items:
        for keyword in item.matched_keywords:
            if keyword not in union:
                union.append(keyword)
    return NewsFeed(items=items, matched_keywords=union, count=len(items))


__all__ = ["NewsFeed", "NewsItemOut", "router"]
