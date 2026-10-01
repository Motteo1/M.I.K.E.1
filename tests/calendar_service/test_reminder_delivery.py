"""P6-T02 · Reminder delivery — due reminders become channel notifications.

The calendar worker already computes due jobs (``ReminderScheduler.due_jobs``)
but only prints them. This contract locks the delivery layer:

- ``services/calendar_service/reminders.py`` gains ``load_active_events`` +
  ``build_reminder_notifications``: read the calendar_event table, schedule
  per-event ``reminder_minutes`` leads, and turn due jobs into
  ``ReminderNotification`` records (event id, user, title, fire time, minutes
  before start).
- ``dispatch_reminders`` enqueues every due notification on the outbox queue
  (the durable Telegram transport) and does not resend already-dispatched
  reminders on the next cycle.
- The API Gateway exposes ``GET /api/v1/reminders/due`` so the UI can surface
  pop-up notifications for the signed-in user (tests/api_gateway side).
"""

from __future__ import annotations

import importlib
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


@pytest.fixture(scope="module")
def reminders_mod() -> Any:
    mod = importlib.import_module("services.calendar_service.reminders")
    missing = [
        name
        for name in (
            "load_active_events",
            "build_reminder_notifications",
            "dispatch_reminders",
            "ReminderNotification",
        )
        if not hasattr(mod, name)
    ]
    if missing:
        pytest.skip(f"P6-T02 RED phase: reminders lacks {missing}")
    return mod


# ── fakes ────────────────────────────────────────────────────────────────────


class _FakeQueue:
    """Records enqueued notifications; satisfies the dispatch seam."""

    def __init__(self) -> None:
        self.enqueued: list[Any] = []

    def enqueue_notification(self, notification: Any) -> None:
        self.enqueued.append(notification)


# ── event loading ────────────────────────────────────────────────────────────


def test_load_active_events_reads_calendar(
    reminders_mod: Any, engine: Engine, seed_event: Any
) -> None:
    event = seed_event(start_minutes_ahead=30, reminder_minutes=[15, 60])
    events = reminders_mod.load_active_events(engine, now=datetime.now(UTC))
    assert len(events) == 1
    loaded = events[0]
    assert loaded.event_id == str(event["id"])
    assert loaded.title == "Dentist"
    assert loaded.reminder_minutes == [15, 60]


def test_load_active_events_skips_cancelled(
    reminders_mod: Any, engine: Engine, seed_event: Any
) -> None:
    seed_event(start_minutes_ahead=30, reminder_minutes=[15], status="cancelled")
    assert reminders_mod.load_active_events(engine, now=datetime.now(UTC)) == []


def test_load_active_events_skips_far_future(
    reminders_mod: Any, engine: Engine, seed_event: Any
) -> None:
    seed_event(start_minutes_ahead=10_000, reminder_minutes=[15])
    assert reminders_mod.load_active_events(engine, now=datetime.now(UTC)) == []


# ── notification building ────────────────────────────────────────────────────


def test_build_notifications_produces_due_leads(
    reminders_mod: Any, engine: Engine, seed_event: Any
) -> None:
    # start = now + 40 min → the 60-min lead fired 20 min ago (due),
    # the 15-min lead fires in 25 min (not yet due).
    seed_event(start_minutes_ahead=40, reminder_minutes=[15, 60])
    now = datetime.now(UTC)
    events = reminders_mod.load_active_events(engine, now=now)
    notifications = reminders_mod.build_reminder_notifications(events, now=now)
    assert len(notifications) == 1, "only the 60-minute lead is due"
    n = notifications[0]
    assert isinstance(n, reminders_mod.ReminderNotification)
    assert n.minutes_before == 60
    assert n.title == "Dentist"
    assert n.event_id.startswith("evt-") or len(n.event_id) == 36


def test_build_notifications_includes_overdue(
    reminders_mod: Any, engine: Engine, seed_event: Any
) -> None:
    """A lead whose fire time passed while the worker was down still fires."""
    seed_event(start_minutes_ahead=5, reminder_minutes=[15, 60])
    now = datetime.now(UTC)
    notifications = reminders_mod.build_reminder_notifications(
        reminders_mod.load_active_events(engine, now=now), now=now
    )
    assert {n.minutes_before for n in notifications} == {15, 60}


def test_notification_carries_user_id(
    reminders_mod: Any, engine: Engine, seed_event: Any
) -> None:
    # start = now + 10 min → the 15-min lead fired 5 min ago (due).
    event = seed_event(start_minutes_ahead=10, reminder_minutes=[15])
    now = datetime.now(UTC)
    n = reminders_mod.build_reminder_notifications(
        reminders_mod.load_active_events(engine, now=now), now=now
    )[0]
    assert n.user_id == str(event["user_id"])


# ── dispatch ─────────────────────────────────────────────────────────────────


def _notification(reminders_mod: Any, event_id: str) -> Any:
    return reminders_mod.ReminderNotification(
        event_id=event_id,
        user_id=str(uuid.uuid4()),
        title="Event",
        fire_at=datetime.now(UTC),
        minutes_before=15,
    )


def test_dispatch_enqueues_every_due_notification(reminders_mod: Any) -> None:
    notifications = [_notification(reminders_mod, f"evt-{i}") for i in range(3)]
    queue = _FakeQueue()
    sent = reminders_mod.dispatch_reminders(queue, notifications)
    assert len(sent) == 3
    assert queue.enqueued == notifications, "queue receives the same records"


def test_dispatch_does_not_resend_after_ack(reminders_mod: Any) -> None:
    """A second cycle with the same due set must not double-send."""
    notifications = [_notification(reminders_mod, "evt-1")]
    queue = _FakeQueue()
    ack: set[str] = set()
    first = reminders_mod.dispatch_reminders(queue, notifications, dispatched=ack)
    second = reminders_mod.dispatch_reminders(queue, notifications, dispatched=ack)
    assert len(first) == 1 and queue.enqueued
    assert second == [], "already-dispatched reminder must not resend"
    assert len(queue.enqueued) == 1
