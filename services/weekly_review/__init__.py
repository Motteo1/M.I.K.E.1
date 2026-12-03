"""§8.8 Weekly Review Agent package (``mike.weekly_review``, P7-T08)."""

from services.weekly_review.agent import (
    MAX_PRIORITIES,
    WeeklyReviewError,
    detect_weekly_review_trigger,
    period_bounds,
    run_weekly_review,
)

__all__ = [
    "MAX_PRIORITIES",
    "WeeklyReviewError",
    "detect_weekly_review_trigger",
    "period_bounds",
    "run_weekly_review",
]
