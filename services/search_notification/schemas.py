"""§3.15 Search & Notifications API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from datetime import datetime  # noqa: TC003 - required at runtime by pydantic

from pydantic import BaseModel, Field

__all__ = ["NewsFeedParams", "SearchQueryRequest", "SearchResultResponse"]


class SearchQueryRequest(BaseModel):
    query_text: str = Field(min_length=1, max_length=1024)
    sources: list[str] = Field(min_length=1)  # tavily / newsapi / ...
    schedule: str = Field(default="0 7 * * *", max_length=64)  # cron
    relevance_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    active: bool = True


class NewsFeedParams(BaseModel):
    from_ts: datetime | None = None
    to_ts: datetime | None = None
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)
    limit: int = Field(default=50, ge=1, le=200)


class SearchResultResponse(BaseModel):
    id: uuid.UUID
    query_id: uuid.UUID
    title: str
    url: str
    snippet: str | None = None
    summary: str | None = None
    relevance_score: float = Field(ge=0.0, le=1.0)
    matched_interests: list[str] = Field(default_factory=list)
    source: str
