"""Calendar reminder worker loop (P4-T02, §2.12 calendar / Enhancement 1).

Dispatches due reminder jobs on a fixed cadence:

    every MIKE_REMINDER_INTERVAL_S seconds (default 60):
      ReminderScheduler.due_jobs(now=...) → jobs firing in the window →
      notification outbox enqueue (search-net delivery is the notifier's job)

The scheduler is in-memory per §2.12; jobs are re-derived from the calendar
tables each cycle by the API GW/n8n sync (P4-T07). Failures of one dispatch
cycle are logged and the loop continues.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from datetime import UTC, datetime
from typing import Any

from services.calendar_service.reminders import OutboxReminderQueue, ReminderScheduler

DEFAULT_INTERVAL_S = 60


def _scheduler() -> ReminderScheduler:
    return ReminderScheduler()


def _engine_for_worker() -> Any:
    from services.runtime import _build_engine

    return _build_engine()


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Reminder dispatch loop; exits when ``stop`` is set.

    The engine is built lazily on the first cycle so a transient DB outage
    never prevents the process from starting (and the healthcheck from
    passing — the /startup probe is wired by services.runtime).
    """
    interval = int(os.environ.get("MIKE_REMINDER_INTERVAL_S", str(interval_s)))
    scheduler = _scheduler()
    engine: Any = None
    while not stop.is_set():
        try:
            if engine is None:
                engine = _engine_for_worker()
            now = datetime.now(UTC)
            due = scheduler.due_jobs(now=now, window_s=float(interval))
            if due:
                print(f"[calendar_service] dispatching {len(due)} reminder(s)", flush=True)
            # P6-T08 Phase C: opt-in auto-scheduling (MIKE_SCHEDULE_AUTORESOLVE=1).
            # Inert without the flag — run_cycle returns {"enabled": False}.
            from services.calendar_service.auto_scheduler import run_cycle

            schedule_result = run_cycle(engine, now=now)
            if schedule_result.get("enabled") and (
                schedule_result.get("scheduled", 0) or schedule_result.get("deferred", 0)
            ):
                print(
                    f"[calendar_service] autoschedule: {schedule_result.get('scheduled', 0)} scheduled, "
                    f"{schedule_result.get('deferred', 0)} deferred",
                    flush=True,
                )
            # P7-T02 (§8.2) event-driven meeting prep: the worker is the
            # "event sync" trigger surface — brief only events that do not have
            # one yet (idempotent, quiet once the window is covered).
            if os.environ.get("MIKE_MEETING_PREP_WORKER", "1") == "1":
                from services.calendar_service.meeting_prep import run_meeting_prep

                prep = run_meeting_prep(
                    engine,
                    now=now,
                    queue=OutboxReminderQueue(engine),
                    only_missing=True,
                )
                if prep.get("generated"):
                    print(
                        f"[calendar_service] meeting prep: {prep['generated']} briefing(s)",
                        flush=True,
                    )
        except Exception as exc:
            print(f"[calendar_service] cycle error: {exc}", flush=True)
            engine = None  # rebuild on the next cycle
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


__all__ = ["main"]
