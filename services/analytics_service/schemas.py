"""§3.10 Analytics (Enhancement 4) API schemas."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 - required at runtime by pydantic
from typing import Any

from pydantic import BaseModel

__all__ = ["AnalyticsResponse", "TrendPoint"]


class TrendPoint(BaseModel):
    ts: datetime
    metrics: dict[str, float]


class AnalyticsResponse(BaseModel):
    period_start: datetime
    period_end: datetime
    summary: dict[str, float]
    trends: list[TrendPoint] = []
    insights: list[str] = []  # LLM-generated
    top_interests: list[tuple[str, float]] = []
    approval_patterns: dict[str, Any] = {}
