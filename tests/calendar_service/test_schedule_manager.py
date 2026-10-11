"""Schedule manager core tests (P6-T08 Phase A - tests-first).

The resolver is pure: no DB, no I/O. Every function is deterministic given
its inputs so unit tests need no fixtures beyond datetimes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from services.calendar_service.schedule_manager import (
    FREE_WINDOW_DEFAULT_END,
    FREE_WINDOW_DEFAULT_START,
    BusyWindow,
    ConflictSeverity,
    FreeSlot,
    ScheduleResolver,
    compute_free_slots,
    expand_recurrence,
    is_within_any,
    overlaps,
)


@pytest.fixture()
def user() -> uuid.UUID:
    return uuid.uuid4()


def bd(day: str, hour: int, minute: int = 0) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00+00:00")


# ── overlaps / containment ───────────────────────────────────────────────────


def test_overlaps_basic() -> None:
    a = (bd("2026-10-09", 9), bd("2026-10-09", 10))
    assert overlaps(a[0], a[1], bd("2026-10-09", 9, 30), bd("2026-10-09", 11))
    assert not overlaps(a[0], a[1], bd("2026-10-09", 10), bd("2026-10-09", 11))
    assert not overlaps(a[0], a[1], bd("2026-10-09", 8), bd("2026-10-09", 9))


def test_is_within_any() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    assert is_within_any(bd("2026-10-09", 9), bd("2026-10-09", 10), busy)
    assert is_within_any(bd("2026-10-09", 9, 15), bd("2026-10-09", 9, 45), busy)
    assert not is_within_any(bd("2026-10-09", 10), bd("2026-10-09", 11), busy)


# ── recurrence expansion ─────────────────────────────────────────────────────


def test_expand_recurrence_daily() -> None:
    start = bd("2026-10-09", 9)
    end = bd("2026-10-09", 9, 30)
    windows = expand_recurrence("FREQ=DAILY;COUNT=3", start, end, start, start + timedelta(days=7))
    assert len(windows) == 3
    assert windows[0][0] == start
    assert windows[2][0] == start + timedelta(days=2)


def test_expand_recurrence_weekly() -> None:
    start = bd("2026-10-05", 9)
    end = bd("2026-10-05", 10)
    windows = expand_recurrence("FREQ=WEEKLY;COUNT=2", start, end, start, start + timedelta(days=14))
    assert [w[0] for w in windows] == [start, start + timedelta(days=7)]


def test_expand_recurrence_count_overrides_horizon() -> None:
    """COUNT caps at horizon; occurrences beyond the horizon are not returned."""
    start = bd("2026-10-01", 9)
    end = bd("2026-10-01", 9, 30)
    windows = expand_recurrence("FREQ=DAILY;COUNT=5", start, end, start, start + timedelta(days=3))
    assert len(windows) == 3  # clipped by the horizon


def test_expand_recurrence_empty_rule_returns_base_window() -> None:
    start = bd("2026-10-09", 9)
    end = bd("2026-10-09", 10)
    assert expand_recurrence(None, start, end, start, end) == [(start, end)]


# ── free slots ───────────────────────────────────────────────────────────────


def test_compute_free_slots_with_one_busy_window() -> None:
    day_start = bd("2026-10-09", 8)
    day_end = bd("2026-10-09", 18)
    busy = [BusyWindow(start=bd("2026-10-09", 12), end=bd("2026-10-09", 13))]
    slots = compute_free_slots(day_start, day_end, busy)
    assert [(s.start, s.end) for s in slots] == [
        (day_start, bd("2026-10-09", 12)),
        (bd("2026-10-09", 13), day_end),
    ]


def test_compute_free_slots_edge_to_edge_busy_is_free() -> None:
    """A busy window ending exactly where the next begins leaves no gap."""
    day_start, day_end = bd("2026-10-09", 8), bd("2026-10-09", 18)
    busy = [
        BusyWindow(start=day_start, end=bd("2026-10-09", 12)),
        BusyWindow(start=bd("2026-10-09", 12), end=day_end),
    ]
    assert compute_free_slots(day_start, day_end, busy) == []


def test_free_slot_fits() -> None:
    slot = FreeSlot(start=bd("2026-10-09", 8), end=bd("2026-10-09", 12))
    assert slot.fits(timedelta(minutes=30))
    assert not slot.fits(timedelta(hours=5))
    assert slot.duration_minutes == 240


# ── classification ───────────────────────────────────────────────────────────


def test_flexible_activity_placed_into_free_slot() -> None:
    day_end = bd("2026-10-09", 18)
    busy = [BusyWindow(start=bd("2026-10-09", 12), end=bd("2026-10-09", 13))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=day_end,
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Deep work",
                "flexibility": "flexible",
                "desired_start": bd("2026-10-09", 9),
                "desired_end": bd("2026-10-09", 9, 30),
                "priority": 3,
                "respect_quiet_hours": False,
            }
        ],
    )
    assert len(plan.scheduled) == 1
    assert plan.scheduled[0].scheduled_start == bd("2026-10-09", 9)


def test_flexible_activity_pushed_after_busy_window() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 13))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Deep work",
                "flexibility": "flexible",
                "desired_start": bd("2026-10-09", 10),
                "desired_end": bd("2026-10-09", 11),
                "priority": 3,
                "respect_quiet_hours": False,
            }
        ],
    )
    assert len(plan.scheduled) == 1
    assert plan.scheduled[0].scheduled_start == bd("2026-10-09", 13), (
        "flexible activity must slide past the busy window to the next free slot"
    )


def test_fixed_activity_inside_busy_is_conflicted_high() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Fixed call",
                "flexibility": "fixed",
                "desired_start": bd("2026-10-09", 9, 30),
                "desired_end": bd("2026-10-09", 10),
                "priority": 2,
                "respect_quiet_hours": False,
            }
        ],
    )
    assert plan.scheduled == []
    assert len(plan.conflicts) == 1
    c = plan.conflicts[0]
    assert c.severity == ConflictSeverity.HARD
    assert c.tier_required == 1  # local record → Tier 1 auto-move


def test_fixed_activity_partially_overlapping_is_soft() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Fixed call",
                "flexibility": "fixed",
                "desired_start": bd("2026-10-09", 9, 30),
                "desired_end": bd("2026-10-09", 10, 30),
                "priority": 2,
                "respect_quiet_hours": False,
            }
        ],
    )
    assert plan.conflicts[0].severity == ConflictSeverity.SOFT


def test_linked_google_event_conflict_is_tier2() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Move synced meeting",
                "flexibility": "fixed",
                "desired_start": bd("2026-10-09", 9),
                "desired_end": bd("2026-10-09", 10),
                "priority": 2,
                "respect_quiet_hours": False,
                "linked_calendar_event_source": "google",
            }
        ],
    )
    assert plan.conflicts[0].tier_required == 2


def test_linked_local_event_conflict_is_tier1() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Move local event",
                "flexibility": "fixed",
                "desired_start": bd("2026-10-09", 9),
                "desired_end": bd("2026-10-09", 10),
                "priority": 2,
                "respect_quiet_hours": False,
                "linked_calendar_event_source": "local",
            }
        ],
    )
    assert plan.conflicts[0].tier_required == 1


def test_priority_sorting_high_priority_gets_first_slot() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 17))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "low",
                "flexibility": "flexible",
                "desired_start": bd("2026-10-09", 9),
                "desired_end": bd("2026-10-09", 10),
                "priority": 1,
                "respect_quiet_hours": False,
            },
            {
                "id": str(uuid.uuid4()),
                "title": "high",
                "flexibility": "flexible",
                "desired_start": bd("2026-10-09", 9),
                "desired_end": bd("2026-10-09", 10),
                "priority": 4,
                "respect_quiet_hours": False,
            },
        ],
    )
    # Only one free slot (17:00-18:00) exists; the highest priority claims it
    # and the lowest-priority activity is deferred (no slot left of >=1h).
    assert [a.title for a in plan.scheduled] == ["high"]
    assert plan.scheduled[0].scheduled_start == bd("2026-10-09", 17)
    assert [d.title for d in plan.deferred] == ["low"]


def test_quiet_hours_respected_when_flagged() -> None:
    """An activity with respect_quiet_hours=True avoids the quiet window."""
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 20),
        horizon_end=bd("2026-10-10", 20),
        busy_windows=[],
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Study",
                "flexibility": "flexible",
                "desired_start": bd("2026-10-09", 23),
                "desired_end": bd("2026-10-09", 23, 30),
                "priority": 2,
                "respect_quiet_hours": True,
            },
        ],
        quiet_hours_start="23:00",
        quiet_hours_end="07:00",
    )
    assert len(plan.scheduled) == 1
    start = plan.scheduled[0].scheduled_start
    assert start is not None and start.hour not in (23, 0, 1, 2, 3, 4, 5, 6)


def test_activity_too_long_marked_deferred() -> None:
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 12),
        busy_windows=[],
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Marathon block",
                "flexibility": "flexible",
                "desired_start": bd("2026-10-09", 8),
                "desired_end": bd("2026-10-09", 12, 30),
                "priority": 3,
                "respect_quiet_hours": False,
            }
        ],
    )
    assert plan.scheduled == []
    assert plan.conflicts == []
    assert len(plan.deferred) == 1
    assert plan.deferred[0].reason == "no_fitting_slot"


def test_no_calendar_link_means_tier1() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    resolver = ScheduleResolver()
    plan = resolver.evaluate(
        now=bd("2026-10-09", 8),
        horizon_end=bd("2026-10-09", 18),
        busy_windows=busy,
        activities=[
            {
                "id": str(uuid.uuid4()),
                "title": "Solo block",
                "flexibility": "fixed",
                "desired_start": bd("2026-10-09", 9),
                "desired_end": bd("2026-10-09", 10),
                "priority": 2,
                "respect_quiet_hours": False,
            }
        ],
    )
    assert plan.conflicts[0].tier_required == 1


def test_default_working_window_constants() -> None:
    assert FREE_WINDOW_DEFAULT_START == "08:00"
    assert FREE_WINDOW_DEFAULT_END == "20:00"


def test_plan_is_deterministic() -> None:
    busy = [BusyWindow(start=bd("2026-10-09", 9), end=bd("2026-10-09", 10))]
    activities = [
        {
            "id": str(uuid.uuid4()),
            "title": "Deep work",
            "flexibility": "flexible",
            "desired_start": bd("2026-10-09", 10),
            "desired_end": bd("2026-10-09", 11),
            "priority": 3,
            "respect_quiet_hours": False,
        }
    ]
    r1 = ScheduleResolver().evaluate(
        now=bd("2026-10-09", 8), horizon_end=bd("2026-10-09", 18), busy_windows=busy, activities=activities
    )
    r2 = ScheduleResolver().evaluate(
        now=bd("2026-10-09", 8), horizon_end=bd("2026-10-09", 18), busy_windows=busy, activities=activities
    )
    assert r1.scheduled[0].scheduled_start == r2.scheduled[0].scheduled_start
