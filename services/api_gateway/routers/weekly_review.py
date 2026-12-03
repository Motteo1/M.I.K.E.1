"""§3.26 Weekly-review gateway surface (P7-T08; ARCHITECTURE.md §8.8).

``POST /api/v1/weekly-review/run`` — compose (or refresh) this week's review;
JWT-scoped, deterministic, no task/calendar mutation. Saving it to the
Knowledge Bank is a Tier 1 ``weekly_review_save`` proposal.

``GET /api/v1/weekly-review/reviews`` — the caller's reviews, newest first.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

weekly_review_router = APIRouter(
    prefix="/api/v1/weekly-review",
    tags=["weekly-review"],
    dependencies=[Depends(get_current_user)],
)

MAX_REVIEWS = 50


class WeeklyReviewResult(BaseModel):
    review_id: str
    week_start: str
    week_end: str
    content_md: str
    stats: dict[str, int]
    priorities: list[dict[str, str]]
    saved_kb_id: str | None = None
    approval_id: str | None = None


class WeeklyReviewSummary(BaseModel):
    review_id: str
    week_start: str
    week_end: str
    approval_id: str | None = None


class WeeklyReviews(BaseModel):
    reviews: list[WeeklyReviewSummary]


class WeeklyReviewRequest(BaseModel):
    propose_save: bool = True


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


@weekly_review_router.post("/run")
def run_weekly_review_endpoint(
    request: Request, user: CurrentUser, body: WeeklyReviewRequest | None = None
) -> WeeklyReviewResult:
    from services.weekly_review.agent import run_weekly_review

    result = run_weekly_review(
        _db_engine(request),
        user_id=user["sub"],
        propose_save=(body.propose_save if body else True),
    )
    return WeeklyReviewResult(**result)


@weekly_review_router.get("/reviews")
def list_weekly_reviews(request: Request, user: CurrentUser) -> WeeklyReviews:
    from sqlalchemy import select

    from mike_common.db import Base

    table = Base.metadata.tables["weekly_review"]
    engine = _db_engine(request)
    with engine.connect() as conn:
        rows = conn.execute(
            select(table)
            .where(table.c.user_id == uuid.UUID(user["sub"]))
            .order_by(table.c.week_start.desc())
            .limit(MAX_REVIEWS)
        ).mappings().fetchall()
    return WeeklyReviews(
        reviews=[
            WeeklyReviewSummary(
                review_id=str(row["id"]),
                week_start=row["week_start"].isoformat(),
                week_end=row["week_end"].isoformat(),
                approval_id=str(row["approval_id"]) if row["approval_id"] else None,
            )
            for row in rows
        ]
    )


__all__ = ["WeeklyReviewResult", "WeeklyReviews", "weekly_review_router"]
