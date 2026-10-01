"""Reminder scheduling (§2.10 ``reminder_minutes`` INTEGER[] default
``{15,60}``).

``compute_reminder_times`` subtracts each lead-time from the event
start; ``ReminderScheduler`` keeps jobs in memory keyed by event id and
supports due-window queries and cancellation.

P6-T02 adds the delivery layer on top of the scheduler:

- ``load_active_events`` reads confirmed calendar events within the reminder
  lookahead window from the database.
- ``build_reminder_notifications`` turns an event's ``reminder_minutes`` leads
  into ``ReminderNotification`` records whose fire time has arrived (including
  leads that came due while the worker was down — nothing is silently lost).
- ``dispatch_reminders`` hands due notifications to a queue (durable transport
  seam) and never re-sends one already dispatched.
- ``OutboxReminderQueue`` is the production adapter: it persists each
  notification as an ``outbox_message`` row tagged ``telegram:<chat_id>`` so
  the telegram worker's reminder flusher delivers it (offline-deferred like
  email, §4.9 semantics).
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence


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


# ── P6-T02 delivery layer ────────────────────────────────────────────────────

DEFAULT_LOOKAHEAD_HOURS = 24


@dataclass(frozen=True)
class _ScheduledEvent:
    event_id: str
    user_id: str
    title: str
    start: datetime
    reminder_minutes: list[int]


@dataclass(frozen=True)
class ReminderNotification:
    """One due reminder, ready for channel dispatch."""

    event_id: str
    user_id: str
    title: str
    fire_at: datetime
    minutes_before: int


def load_active_events(engine: Any, *, now: datetime) -> list[_ScheduledEvent]:
    """Confirmed events starting within the reminder lookahead window."""
    from mike_common.db import Base

    lookahead_h = float(os.environ.get("MIKE_REMINDER_LOOKAHEAD_HOURS", DEFAULT_LOOKAHEAD_HOURS))
    horizon = now + timedelta(hours=lookahead_h)
    table = Base.metadata.tables["calendar_event"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                table.c.id,
                table.c.user_id,
                table.c.title,
                table.c.start_time,
                table.c.reminder_minutes,
            )
            .where(table.c.status == "confirmed")
            .where(table.c.start_time > now)
            .where(table.c.start_time <= horizon)
        ).fetchall()
    return [
        _ScheduledEvent(
            event_id=str(r.id),
            user_id=str(r.user_id),
            title=r.title,
            start=r.start_time if r.start_time.tzinfo else r.start_time.replace(tzinfo=UTC),
            reminder_minutes=list(r.reminder_minutes or []),
        )
        for r in rows
    ]


def build_reminder_notifications(
    events: Sequence[_ScheduledEvent], *, now: datetime
) -> list[ReminderNotification]:
    """Due leads across the given events (overdue ones included).

    Computed directly from ``compute_reminder_times`` rather than via
    ``ReminderScheduler.schedule`` — the scheduler skips past fire-times
    entirely (the right behavior when scheduling far-ahead events), while
    delivery must catch up on leads that came due while the worker was
    down. A lead is due when ``fire_at <= now`` and its event has not
    started yet; ``dispatch_reminders`` owns the no-resend guarantee.
    """
    notifications: list[ReminderNotification] = []
    for event in events:
        for fire_at in compute_reminder_times(event.start, event.reminder_minutes):
            if fire_at > now or event.start <= now:
                continue
            minutes = int((event.start - fire_at).total_seconds() // 60)
            notifications.append(
                ReminderNotification(
                    event_id=event.event_id,
                    user_id=event.user_id,
                    title=event.title,
                    fire_at=fire_at,
                    minutes_before=minutes,
                )
            )
    return sorted(notifications, key=lambda n: n.fire_at)


def dispatch_reminders(
    queue: Any,
    notifications: Iterable[ReminderNotification],
    *,
    dispatched: set[str] | None = None,
) -> list[ReminderNotification]:
    """Send due notifications to the queue; skip already-dispatched events."""
    ack = dispatched if dispatched is not None else set()
    sent: list[ReminderNotification] = []
    for notification in notifications:
        if notification.event_id in ack:
            continue
        queue.enqueue_notification(notification)
        ack.add(notification.event_id)
        sent.append(notification)
    return sent


class OutboxReminderQueue:
    """Production queue seam: persists notifications as telegram outbox rows."""

    def __init__(self, engine: Any) -> None:
        self._engine = engine

    def enqueue_notification(self, notification: ReminderNotification) -> None:
        from mike_common.db import Base

        table = Base.metadata.tables["outbox_message"]
        chat_id = _telegram_chat_id(self._engine, notification.user_id)
        recipient = f"telegram:{chat_id}" if chat_id else f"telegram-user:{notification.user_id}"
        with self._engine.begin() as conn:
            conn.execute(
                table.insert().values(
                    id=uuid.uuid4(),
                    user_id=uuid.UUID(notification.user_id),
                    recipient=recipient,
                    subject=f"[Reminder] {notification.title}",
                    body=(
                        f"{notification.title} starts in {notification.minutes_before} minute(s) "
                        f"(at {notification.fire_at.isoformat()})."
                    ),
                    attachments=json.dumps([]),
                )
            )


def _telegram_chat_id(engine: Any, user_id: str) -> int | None:
    from mike_common.db import Base

    table = Base.metadata.tables["user"]
    with engine.connect() as conn:
        row = conn.execute(
            select(table.c.telegram_chat_id).where(table.c.id == uuid.UUID(user_id))
        ).fetchone()
    return row[0] if row else None


__all__ = [
    "DEFAULT_LOOKAHEAD_HOURS",
    "OutboxReminderQueue",
    "ReminderJob",
    "ReminderNotification",
    "ReminderScheduler",
    "build_reminder_notifications",
    "compute_reminder_times",
    "dispatch_reminders",
    "load_active_events",
]
