"""Shared UTC normalisation and period windows (T10 efficiency).

Four agents used to carry verbatim copies of ``_as_utc`` and two slightly
different ``period_bounds`` implementations. Centralising them removes the
drift risk when ISO-week rules change.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

__all__ = ["PERIODS", "as_utc", "period_bounds"]

PERIODS: tuple[str, ...] = ("day", "week")


def as_utc(value: datetime) -> datetime:
    """Treat a naive datetime as UTC; leave an aware one untouched."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def period_bounds(period: str, now: datetime) -> tuple[datetime, datetime]:
    """UTC window for ``day`` (today) or ``week`` (this ISO week, Mon-Sun)."""
    if period not in PERIODS:
        raise ValueError(f"invalid period: {period!r}")
    today = now.astimezone(UTC).date()
    if period == "day":
        start = datetime(today.year, today.month, today.day, tzinfo=UTC)
        return start, start + timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    start = datetime(monday.year, monday.month, monday.day, tzinfo=UTC)
    return start, start + timedelta(days=7)
