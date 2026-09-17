"""Reminder scheduling (§2.10 ``reminder_minutes`` INTEGER[] default
``{15,60}``).

``compute_reminder_times`` subtracts each lead-time from the event
start; ``ReminderScheduler`` keeps jobs in memory keyed by event id and
supports due-window queries and cancellation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


def compute_reminder_times(start: datetime, reminder_minutes: list[int]) -> list[datetime]:
    """Fire-times for each reminder lead (unordered input, sorted output)."""
    return sorted(start - timedelta(minutes=m) for m in reminder_minutes)


@dataclass(frozen=True)
class ReminderJob:
    event_id: str
    fire_at: datetime


class ReminderScheduler:
    def __init__(self) -> None:
        self._jobs: dict[str, list[ReminderJob]] = {}

    def schedule(
        self,
        *,
        event_id: str,
        start: datetime,
        reminder_minutes: list[int],
        now: datetime | None = None,
    ) -> list[ReminderJob]:
        """Create reminder jobs; past fire-times are skipped entirely."""
        if start.tzinfo is None:
            start = start.replace(tzinfo=UTC)
        reference = now if now is not None else datetime.now(UTC)
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=UTC)
        jobs: list[ReminderJob] = []
        for fire_at in compute_reminder_times(start, reminder_minutes):
            if fire_at <= reference:
                continue
            job = ReminderJob(event_id=event_id, fire_at=fire_at)
            self._jobs.setdefault(event_id, []).append(job)
            jobs.append(job)
        return jobs

    def cancel(self, event_id: str) -> None:
        self._jobs.pop(event_id, None)

    def due_jobs(self, *, now: datetime, window_s: float = 0.0) -> list[ReminderJob]:
        """Jobs firing within ``window_s`` ahead of ``now`` — plus any
        overdue ones (fire_at <= horizon, i.e. ready to dispatch)."""
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        horizon = now + timedelta(seconds=window_s)
        due: list[ReminderJob] = [
            job
            for jobs in self._jobs.values()
            for job in jobs
            if job.fire_at <= horizon
        ]
        return sorted(due, key=lambda j: j.fire_at)


__all__ = ["ReminderJob", "ReminderScheduler", "compute_reminder_times"]
