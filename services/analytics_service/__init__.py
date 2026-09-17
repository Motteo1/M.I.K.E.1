"""Analytics Service (P2-T14, ARCHITECTURE.md §2.13, §3.10, Enhancement 4)."""

from services.analytics_service.schemas import AnalyticsResponse, TrendPoint
from services.analytics_service.service import (
    AnalyticsService,
    Dashboard,
    MetricRecord,
    MetricRepository,
    MetricValidationError,
    UpsertError,
)

__all__ = [
    "AnalyticsResponse",
    "AnalyticsService",
    "Dashboard",
    "MetricRecord",
    "MetricRepository",
    "MetricValidationError",
    "TrendPoint",
    "UpsertError",
]
