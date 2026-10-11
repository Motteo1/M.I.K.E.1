"""Schedule manager core (P6-T08) - pure conflict-resolution layer.

``ScheduleResolver`` treats everything hard-coded (calendar events, task
deadlines, cron notifications) as immovable busy windows and places only
*flexible* activities into the gaps. Approval tiers mirror
``classify_sync_tier``:

- conflicts on records with no synced provider -> Tier 1 (auto, local move)
- conflicts touching a Google-synced event -> Tier 2 (standard approval)

No I/O anywhere: inputs are plain windows + activity dicts, so the API
router, the runtime worker loop, and tests all feed the same pure function.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "FREE_WINDOW_DEFAULT_END",
    "FREE_WINDOW_DEFAULT_START",
    "BusyWindow",
    "Conflict",
    "ConflictPlan",
    "ConflictSeverity",
    "DeferredActivity",
    "FreeSlot",
    "ScheduleResolver",
    "ScheduledPlacement",
    "compute_free_slots",
    "expand_recurrence",
    "is_within_any",
    "overlaps",
]


FREE_WINDOW_DEFAULT_START = "08:00"
FREE_WINDOW_DEFAULT_END = "20:00"

_MIN_SLOT_MINUTES = int(os.environ.get("MIKE_MIN_SLOT_MINUTES", "15"))
_DOW_BY_NAME = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}


class ConflictSeverity(Enum):
    HARD = "hard"    # fully inside a busy window
    SOFT = "soft"    # partial overlap


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    """Half-open interval overlap: [a_start, a_end) vs [b_start, b_end)."""
    return a_start < b_end and b_start < a_end


def is_within_any(
    start: datetime, end: datetime, busy: Sequence[BusyWindow]
) -> bool:
    """True when [start, end) is fully contained inside any busy window."""
    return any(w.start <= start and end <= w.end for w in busy)


def expand_recurrence(
    rule: str | None,
    start: datetime,
    end: datetime,
    horizon_start: datetime,
    horizon_end: datetime,
) -> list[tuple[datetime, datetime]]:
    """Expand an RRULE into concrete (start, end) windows within the horizon.

    Supports FREQ=DAILY / WEEKLY with optional COUNT and UNTIL. Unknown or
    missing rules return the base window as-is (the common local-event case).
    Duration is preserved across occurrences; if a daily rule's interval is
    shorter than the duration the base duration is still used and overlapping
    occurrences are emitted as-is (busy-set semantics tolerate overlaps).
    """
    if not rule:
        return [(start, end)]

    fields = dict(
        part.split("=", 1) for part in rule.split(";") if "=" in part
    )
    freq = (fields.get("FREQ") or "").upper()
    count = int(fields["COUNT"]) if "COUNT" in fields else None
    until_raw = fields.get("UNTIL")
    until: datetime | None = None
    if until_raw:
        u = until_raw.rstrip("Z")
        until = datetime.fromisoformat(u)
        if until.tzinfo is None:
            until = until.replace(tzinfo=UTC)
    interval = int(fields.get("INTERVAL", "1"))

    step: timedelta | None = None
    if freq == "DAILY":
        step = timedelta(days=interval)
    elif freq == "WEEKLY":
        step = timedelta(weeks=interval)
    else:
        # Monthly/yearly/SECONDLY/etc. unsupported here stay conservative:
        # treat the base window as always busy within the horizon.
        return [(start, end)]

    duration = end - start
    windows: list[tuple[datetime, datetime]] = []
    i = 0
    while True:
        occ_start = start + step * i
        occ_end = occ_start + duration
        if occ_start >= horizon_end:
            break
        if occ_end > horizon_start:
            windows.append((occ_start, occ_end))
        i += 1
        if count is not None and i >= count:
            break
        if until is not None and occ_start + step > until:
            break
    return windows


@dataclass(frozen=True, slots=True)
class BusyWindow:
    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True)
class FreeSlot:
    start: datetime
    end: datetime

    @property
    def duration_minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)

    def fits(self, duration: timedelta) -> bool:
        return self.end - self.start >= duration


def compute_free_slots(
    window_start: datetime,
    window_end: datetime,
    busy: Sequence[BusyWindow],
) -> list[FreeSlot]:
    """Subtract busy windows from an outer window into sorted free slots."""
    if window_end <= window_start:
        return []
    cuts = sorted(
        (w for w in busy if w.start < window_end and w.end > window_start),
        key=lambda w: w.start,
    )
    free: list[FreeSlot] = []
    cursor = window_start
    for w in cuts:
        if w.start > cursor:
            free.append(FreeSlot(start=cursor, end=w.start))
        cursor = max(cursor, w.end)
    if cursor < window_end:
        free.append(FreeSlot(start=cursor, end=window_end))
    return free


def _parse_hhmm(value: str) -> time:
    return time.fromisoformat(f"{value}:00")


def _quiet_clip(
    day_start: datetime,
    day_end: datetime,
    quiet_start: str,
    quiet_end: str,
) -> tuple[list[BusyWindow], datetime, datetime]:
    """Turn a daily quiet-hours pair into extra busy windows per day.

    Quiet windows crossing midnight are split into same-day segments; e.g.
    23:00-07:00 on a 08:00-20:00 assessment grid yields per-day 20:00-end and
    start-08:00 edges. Only segments intersecting the grid are returned.
    """
    quiet_blocks: list[BusyWindow] = []
    qs = _parse_hhmm(quiet_start)
    qe = _parse_hhmm(quiet_end)
    day = datetime.combine(day_start.date(), time.min, tzinfo=day_start.tzinfo or UTC)
    end_day = datetime.combine(day_end.date(), time(23, 59, 59, 999999), tzinfo=day_end.tzinfo or UTC)
    while day < end_day:
        next_day = day + timedelta(days=1)
        if qs < qe:
            # Same-day block (e.g. 12:00-13:00 lunch).
            s = datetime.combine(day.date(), qs, tzinfo=day.tzinfo)
            e = datetime.combine(day.date(), qe, tzinfo=day.tzinfo)
            quiet_blocks.append(BusyWindow(start=s, end=e))
        else:
            # Crosses midnight: [day 00:00 -> qe) and [day qs -> next 00:00).
            s1 = datetime.combine(day.date(), time.min, tzinfo=day.tzinfo)
            e1 = datetime.combine(day.date(), qe, tzinfo=day.tzinfo)
            s2 = datetime.combine(day.date(), qs, tzinfo=day.tzinfo)
            e2 = next_day
            quiet_blocks.append(BusyWindow(start=s1, end=e1))
            quiet_blocks.append(BusyWindow(start=s2, end=min(e2, end_day)))
        day = next_day
    return quiet_blocks, day_start, day_end


@dataclass(frozen=True, slots=True)
class ScheduledPlacement:
    activity_id: str
    title: str
    scheduled_start: datetime
    scheduled_end: datetime
    priority: int


@dataclass(frozen=True, slots=True)
class Conflict:
    activity_id: str
    title: str
    desired_window: tuple[datetime, ...] = ()
    busy_start: datetime | None = None
    busy_end: datetime | None = None
    severity: ConflictSeverity = ConflictSeverity.SOFT
    tier_required: int = 1

    @property
    def desired_start(self) -> datetime | None:
        return self.desired_window[0] if self.desired_window else None

    @property
    def desired_end(self) -> datetime | None:
        return self.desired_window[1] if self.desired_window else None


@dataclass(frozen=True, slots=True)
class DeferredActivity:
    activity_id: str
    title: str
    reason: str


@dataclass(frozen=True, slots=True)
class ConflictPlan:
    scheduled: list[ScheduledPlacement] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    deferred: list[DeferredActivity] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return not self.conflicts and not self.deferred


def _tier_for(
    *, linked_calendar_event_source: str | None, severity: ConflictSeverity
) -> int:
    """§5 Enhancement-1 tier logic, mirrored from classify_sync_tier.

    Google-synced state is never touched automatically (Tier 2); local-only
    moves are Tier 1.
    """
    if linked_calendar_event_source == "google":
        return 2
    return 1


# FLEX consideration: an activity explicitly opt-out of quiet hours keeps its
# user-provided slot even inside quiet time; the flag only binds flexible
# placement (fixed activities flagged quiet-aware are still conflict-checked).


class ScheduleResolver:
    """Pure evaluation of activities against busy windows."""

    def evaluate(
        self,
        *,
        now: datetime,
        horizon_end: datetime,
        busy_windows: Sequence[BusyWindow],
        activities: Sequence[dict[str, Any]],
        quiet_hours_start: str | None = None,
        quiet_hours_end: str | None = None,
    ) -> ConflictPlan:
        """Place or classify each activity.

        Activity dict shape (all datetimes ISO or aware):

            id, title, flexibility ('fixed'|'flexible'),
            desired_start, desired_end, priority (1-4),
            respect_quiet_hours (bool), linked_calendar_event_source
            ('google'|'local'|None), recurrence_rule (str|None)

        High priority first: priority 4 claims the best free slot before
        priority 1. All timezone-aware; naive inputs are treated as UTC,
        matching the project-wide convention in calendar_service.
        """

        def _aware(dt: Any) -> datetime:
            if isinstance(dt, datetime):
                if dt.tzinfo is None:
                    return dt.replace(tzinfo=now.tzinfo or UTC)
                return dt
            return datetime.fromisoformat(str(dt)).replace(tzinfo=UTC)



        # Assessment grid: each day 08:00-20:00 (defaults) becomes free space.
        busy: list[BusyWindow] = []
        busy.extend(busy_windows)
        if quiet_hours_start and quiet_hours_end:
            # Quiet blocks sit in the busy set for placement caution: the
            # resolver never *removes* busy time, so this broadens caution,
            # never shrinks it. Flexible activities explicitly opting out of
            # quiet hours get their slots clipped back out below.
            busy.extend(
                _quiet_clip(now, horizon_end, quiet_hours_start, quiet_hours_end)[0]
            )

        placements: list[ScheduledPlacement] = []
        conflicts: list[Conflict] = []
        deferred: list[DeferredActivity] = []

        # Sort by priority descending (4 first), then by desired_start for
        # determinism among equal priorities; ids break exact ties so the
        # order is total even for duplicate datetimes.
        ordered = sorted(
            enumerate(activities),
            key=lambda pair: (
                -int(pair[1].get("priority", 2)),
                _aware(pair[1].get("desired_start", now)),
                str(pair[1].get("id", "")),
            ),
        )

        for _idx, act in ordered:
            act_id = str(act.get("id", ""))
            title = str(act.get("title", ""))
            flexibility = str(act.get("flexibility", "flexible"))
            desired_start = _aware(act["desired_start"])
            desired_end = _aware(act["desired_end"])
            priority = int(act.get("priority", 2))
            respect_quiet = bool(act.get("respect_quiet_hours", False))
            linked_source = act.get("linked_calendar_event_source")
            recurrence = act.get("recurrence_rule")

            if desired_end <= desired_start:
                deferred.append(
                    DeferredActivity(activity_id=act_id, title=title, reason="invalid_window")
                )
                continue

            duration = desired_end - desired_start

            # Expand the activity's own recurring allocation: a recurring
            # *fixed* activity spawns a conflict per occurrence.
            occurrences = expand_recurrence(
                recurrence,
                desired_start,
                desired_end,
                now,
                horizon_end,
            )

            if flexibility == "fixed":
                # Check every occurrence against the busy set.
                hard = soft = False
                tier = _tier_for(
                    linked_calendar_event_source=linked_source, severity=ConflictSeverity.SOFT
                )
                for _occ_no, (occ_start, occ_end) in enumerate(occurrences):
                    for w in busy:
                        if not overlaps(occ_start, occ_end, w.start, w.end):
                            continue
                        fully = is_within_any(occ_start, occ_end, [w])
                        if fully:
                            hard = True
                        else:
                            soft = True
                        tier = max(
                            tier,
                            _tier_for(
                                linked_calendar_event_source=linked_source,
                                severity=ConflictSeverity.SOFT,
                            ),
                        )
                if hard or soft:
                    worst = ConflictSeverity.HARD if hard else ConflictSeverity.SOFT
                    tier = max(
                        tier,
                        _tier_for(
                            linked_calendar_event_source=linked_source,
                            severity=worst,
                        ),
                    )
                    conflicts.append(
                        Conflict(
                            activity_id=act_id,
                            title=title,
                            desired_window=(desired_start, desired_end),
                            severity=worst,
                            tier_required=tier,
                        )
                    )
                else:
                    placements.append(
                        ScheduledPlacement(
                            activity_id=act_id,
                            title=title,
                            scheduled_start=desired_start,
                            scheduled_end=desired_end,
                            priority=priority,
                        )
                    )
                continue

            # Flexible: slide past placed activities and busy windows.
            claimed: list[BusyWindow] = list(busy)
            for placed in placements:
                claimed.append(
                    BusyWindow(start=placed.scheduled_start, end=placed.scheduled_end)
                )
            # Free slots within [max(now, desired_start), horizon_end].
            slot_window_start = max(now, desired_start)
            slot_window_end = horizon_end
            candidates = compute_free_slots(slot_window_start, slot_window_end, claimed)
            if respect_quiet is False and quiet_hours_start and quiet_hours_end:
                # Explicit opt-out: the resolver does not impose quiet hours
                # on an activity that flagged itself quiet-agnostic. Quiet
                # blocks were already added to ``busy`` above; re-open them
                # here by subtracting them from the candidate slots.
                reopened: list[FreeSlot] = []
                for slot in candidates:
                    reopened.extend(
                        _clip_slot_against_quiet(
                            slot, now, slot_window_end, quiet_hours_start, quiet_hours_end
                        )
                    )
                candidates = reopened

            chosen: FreeSlot | None = None
            for slot in candidates:
                if not slot.fits(duration):
                    continue
                if slot.start < slot_window_start:
                    continue
                if slot.duration_minutes < _MIN_SLOT_MINUTES:
                    continue
                chosen = slot
                break
            if chosen is None:
                deferred.append(
                    DeferredActivity(activity_id=act_id, title=title, reason="no_fitting_slot")
                )
                continue
            start = max(chosen.start, desired_start)
            end = start + duration
            if end > chosen.end:
                deferred.append(
                    DeferredActivity(activity_id=act_id, title=title, reason="no_fitting_slot")
                )
                continue
            placements.append(
                ScheduledPlacement(
                    activity_id=act_id, title=title, scheduled_start=start, scheduled_end=end, priority=priority
                )
            )

        return ConflictPlan(scheduled=placements, conflicts=conflicts, deferred=deferred)


def _clip_slot_against_quiet(
    slot: FreeSlot,
    grid_start: datetime,
    grid_end: datetime,
    quiet_start: str,
    quiet_end: str,
) -> list[FreeSlot]:
    """Split ``slot`` into sub-slots that avoid the daily quiet pair."""
    blocks, _s, _e = _quiet_clip(grid_start, grid_end, quiet_start, quiet_end)
    return compute_free_slots(
        slot.start,
        slot.end,
        [b for b in blocks if overlaps(slot.start, slot.end, b.start, b.end)],
    )
