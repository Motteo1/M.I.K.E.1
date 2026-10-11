"""Auto-scheduling worker (P6-T08 Phase C) — opt-in, default OFF.

When ``MIKE_SCHEDULE_AUTORESOLVE=1`` is set, the calendar runtime worker
evaluates pending/flexible activities each cycle via the pure
:class:`ScheduleResolver` and persists placements:

- resolved placements  -> ``scheduled`` status + scheduled_start/end
- unplaceable          -> ``deferred`` status (reason recorded in the
                          resolution_status only; no extra table)
- never touches provider-synced events and never deletes anything

With the flag unset (default) this module is inert: ``run_cycle`` returns
``{"enabled": False}`` and the worker loop skips scheduling entirely, so
behaviour is byte-identical to Phase A/B deployments.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from services.calendar_service.schedule_manager import ScheduleResolver

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.engine import Engine

__all__ = ["auto_resolve_enabled", "run_cycle"]


def auto_resolve_enabled() -> bool:
    """Phase C is opt-in: ``MIKE_SCHEDULE_AUTORESOLVE=1`` enables it."""
    return os.environ.get("MIKE_SCHEDULE_AUTORESOLVE", "") == "1"


def _fetch_pending_activities(engine: Engine, *, now: datetime) -> Sequence[Any]:
    from sqlalchemy import select

    from mike_common.db import Base

    table = Base.metadata.tables["scheduled_activity"]
    with engine.connect() as conn:
        return conn.execute(
            select(table)
            .where(table.c.resolution_status == "pending")
            .where(table.c.desired_end > now)
            .order_by(table.c.desired_start)
            .limit(200)
        ).fetchall()


def _fetch_busy_windows(
    engine: Engine, user_ids: set[uuid.UUID], *, now: datetime, horizon: datetime
) -> Sequence[Any]:
    from sqlalchemy import select

    from mike_common.db import Base

    if not user_ids:
        return []
    table = Base.metadata.tables["calendar_event"]
    with engine.connect() as conn:
        return conn.execute(
            select(table.c.user_id, table.c.start_time, table.c.end_time)
            .where(table.c.user_id.in_(user_ids))
            .where(table.c.status == "confirmed")
            .where(table.c.end_time > now)
            .where(table.c.start_time < horizon)
        ).fetchall()


def _apply_plan(engine: Engine, plan: Any) -> dict[str, int]:
    """Persist a resolver plan into scheduled_activity rows."""

    from mike_common.db import Base

    table = Base.metadata.tables["scheduled_activity"]
    counts = {"scheduled": 0, "deferred": 0}
    with engine.begin() as conn:
        for placement in plan.scheduled:
            conn.execute(
                table.update()
                .where(table.c.id == uuid.UUID(placement.activity_id))
                .values(
                    scheduled_start=placement.scheduled_start,
                    scheduled_end=placement.scheduled_end,
                    resolution_status="scheduled",
                )
            )
            counts["scheduled"] += 1
        for deferred in plan.deferred:
            conn.execute(
                table.update()
                .where(table.c.id == uuid.UUID(deferred.activity_id))
                .values(resolution_status="deferred")
            )
            counts["deferred"] += 1
    return counts


def run_cycle(engine: Engine, *, now: datetime | None = None) -> dict[str, Any]:
    """One auto-scheduling pass. Inert unless ``MIKE_SCHEDULE_AUTORESOLVE=1``."""
    if not auto_resolve_enabled():
        return {"enabled": False}
    now = now or datetime.now(UTC)
    lookahead_h = float(os.environ.get("MIKE_SCHEDULE_LOOKAHEAD_H", "168"))
    horizon = now + timedelta(hours=lookahead_h)

    rows = _fetch_pending_activities(engine, now=now)
    if not rows:
        return {"enabled": True, "scheduled": 0, "deferred": 0}

    user_ids = {r.user_id for r in rows}
    event_rows = _fetch_busy_windows(engine, user_ids, now=now, horizon=horizon)

    resolver = ScheduleResolver()
    totals = {"scheduled": 0, "deferred": 0}
    for user_id in user_ids:
        user_activities = [
            {
                "id": str(r.id),
                "title": r.title,
                "flexibility": r.flexibility,
                "desired_start": r.desired_start if r.desired_start.tzinfo else r.desired_start.replace(tzinfo=UTC),
                "desired_end": r.desired_end if r.desired_end.tzinfo else r.desired_end.replace(tzinfo=UTC),
                "priority": r.priority,
                "respect_quiet_hours": bool(r.respect_quiet_hours),
            }
            for r in rows
            if r.user_id == user_id and r.flexibility == "flexible"
        ]
        if not user_activities:
            continue
        busy = [
            w
            for r in event_rows
            if r.user_id == user_id
            for w in [
                type(
                    "W",
                    (),
                    {
                        "start": r.start_time if r.start_time.tzinfo else r.start_time.replace(tzinfo=UTC),
                        "end": r.end_time if r.end_time.tzinfo else r.end_time.replace(tzinfo=UTC),
                    },
                )()
            ]
        ]
        plan = resolver.evaluate(
            now=now,
            horizon_end=horizon,
            busy_windows=busy,
            activities=user_activities,
        )
        counts = _apply_plan(engine, plan)
        totals["scheduled"] += counts["scheduled"]
        totals["deferred"] += counts["deferred"]
    return {"enabled": True, **totals}
