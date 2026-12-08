"""T10: shared ``mike_common.timeutil`` contracts."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from mike_common.timeutil import as_utc, period_bounds


def test_as_utc_stamps_naive_and_keeps_aware() -> None:
    naive = datetime(2026, 12, 7, 9, 0)
    assert as_utc(naive) == datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    aware = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    assert as_utc(aware) is aware


def test_day_bounds_start_at_utc_midnight() -> None:
    now = datetime(2026, 12, 7, 15, 30, tzinfo=UTC)
    start, end = period_bounds("day", now)
    assert start == datetime(2026, 12, 7, tzinfo=UTC)
    assert end == datetime(2026, 12, 8, tzinfo=UTC)


def test_week_bounds_are_the_iso_week() -> None:
    # 2026-12-07 is a Monday.
    now = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    start, end = period_bounds("week", now)
    assert start == datetime(2026, 12, 7, tzinfo=UTC)
    assert end == datetime(2026, 12, 14, tzinfo=UTC)


def test_period_bounds_rejects_unknown_period() -> None:
    with pytest.raises(ValueError):
        period_bounds("month", datetime.now(UTC))
