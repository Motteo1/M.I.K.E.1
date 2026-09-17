"""Analytics Service (P2-T14, ARCHITECTURE.md §2.13, §3.10, Enhancement 4)."""

from services.analytics_service.service import (
    AnalyticsService,
    Dashboard,
    MetricRecord,
    MetricRepository,
    MetricValidationError,
    TrendPoint,
    UpsertError,
)

__all__ = [
    "AnalyticsService",
    "Dashboard",
    "MetricRecord",
    "MetricRepository",
    "MetricValidationError",
    "TrendPoint",
    "UpsertError",
]
