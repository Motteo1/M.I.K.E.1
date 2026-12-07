"""§3.5 read-only surface: the user's interest keywords.

``GET /api/v1/interests`` is the digest workflows' context read. Ranking or
saving new interests stays with the approval flow (``interest_auto_discovered
_save``, Tier 1) — this endpoint never writes.
"""

from __future__ import annotations

import uuid
from datetime import datetime  # noqa: TC003 - pydantic resolves this annotation
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1",
    tags=["digests"],
    dependencies=[Depends(get_current_user)],
)


class InterestOut(BaseModel):
    id: uuid.UUID
    keyword: str
    category: str | None = None
    weight: float
    source: str
    created_at: datetime | None = None


class InterestList(BaseModel):
    items: list[InterestOut]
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


@router.get("/interests", response_model=InterestList)
def list_interests(
    request: Request,
    user: CurrentUser,
    min_weight: float = Query(0.0, ge=0.0, le=1.0),
    limit: int = Query(100, ge=1, le=500),
) -> InterestList:
    """Interest keywords above ``min_weight``, strongest first."""
    from mike_common.db import Base

    table = Base.metadata.tables["interest_keyword"]
    session = _session(request)
    try:
        rows = session.execute(
            table.select()
            .where(table.c.user_id == _user_id(user))
            .where(table.c.weight >= min_weight)
            .order_by(table.c.weight.desc(), table.c.keyword)
            .limit(limit)
        ).fetchall()
    finally:
        session.close()

    items = [
        InterestOut(
            id=row.id,
            keyword=row.keyword,
            category=row.category,
            weight=float(row.weight),
            source=row.source,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return InterestList(items=items, count=len(items))


__all__ = ["InterestList", "InterestOut", "router"]
