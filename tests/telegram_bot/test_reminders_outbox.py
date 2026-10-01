"""P6-T02 · Telegram reminder flusher over the durable outbox.

Reminders persisted by ``OutboxReminderQueue`` land in ``outbox_message``
tagged ``telegram:<chat_id>``. The telegram worker flushes them each cycle:

- pending telegram rows are delivered via the injected sender and marked
  ``sent`` with a timestamp;
- a failed send keeps the row ``pending`` (defer ≠ fail, §4.9 semantics —
  attempts are not consumed by connectivity outages);
- email rows (and anything not ``telegram:``-tagged) are never touched by
  this flusher — the SMTP flusher owns those;
- sent rows are never re-sent.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401  (registers tables)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


def _seed_reminder(
    db_session: Session,
    *,
    recipient: str = "telegram:424242",
    status: str = "pending",
) -> uuid.UUID:
    row_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["outbox_message"]
        .insert()
        .values(
            id=row_id,
            user_id=uuid.uuid4(),
            recipient=recipient,
            subject="[Reminder] Dentist",
            body="Dentist starts in 60 minute(s).",
            status=status,
        )
    )
    db_session.commit()
    return row_id


class _FakeSender:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.fail = fail

    def __call__(self, recipient: str, subject: str, body: str) -> bool:
        self.calls.append((recipient, subject, body))
        if self.fail:
            raise RuntimeError("telegram send failed")
        return True


@pytest.fixture()
def flusher() -> Any:
    import importlib

    try:
        return importlib.import_module("services.telegram_bot.reminders_outbox")
    except ModuleNotFoundError:
        pytest.skip("P6-T02 RED phase: reminders_outbox not implemented yet")


# ── delivery ─────────────────────────────────────────────────────────────────


def test_pending_telegram_rows_are_sent(
    flusher: Any, db_session: Session, _unused: Any = None
) -> None:
    row_id = _seed_reminder(db_session)
    sender = _FakeSender()
    summary = flusher.flush_reminders(db_session.get_bind(), sender)
    assert summary["sent"] == 1
    assert sender.calls == [("424242", "[Reminder] Dentist", "Dentist starts in 60 minute(s).")]
    row = db_session.execute(
        Base.metadata.tables["outbox_message"].select().where(
            Base.metadata.tables["outbox_message"].c.id == row_id
        )
    ).fetchone()
    assert row is not None
    assert row.status == "sent"
    assert row.sent_at is not None


def test_send_failure_defers_row_and_keeps_pending(
    flusher: Any, db_session: Session
) -> None:
    row_id = _seed_reminder(db_session)
    summary = flusher.flush_reminders(db_session.get_bind(), _FakeSender(fail=True))
    assert summary["deferred"] == 1
    row = db_session.execute(
        Base.metadata.tables["outbox_message"].select().where(
            Base.metadata.tables["outbox_message"].c.id == row_id
        )
    ).fetchone()
    assert row is not None
    assert row.status == "pending", "defer ≠ fail: the row must stay pending"
    assert row.attempts == 0, "connectivity outages must not consume attempts"


def test_email_rows_untouched(flusher: Any, db_session: Session) -> None:
    email_id = _seed_reminder(db_session, recipient="dest@example.com")
    sender = _FakeSender()
    flusher.flush_reminders(db_session.get_bind(), sender)
    assert sender.calls == [], "the telegram flusher must not send email rows"
    row = db_session.execute(
        Base.metadata.tables["outbox_message"].select().where(
            Base.metadata.tables["outbox_message"].c.id == email_id
        )
    ).fetchone()
    assert row is not None
    assert row.status == "pending"


def test_sent_rows_not_resent(flusher: Any, db_session: Session) -> None:
    _seed_reminder(db_session, status="sent")
    sender = _FakeSender()
    summary = flusher.flush_reminders(db_session.get_bind(), sender)
    assert summary["sent"] == 0 and sender.calls == []


def test_empty_outbox_is_quiet(flusher: Any, db_session: Session) -> None:
    summary = flusher.flush_reminders(db_session.get_bind(), _FakeSender())
    assert summary == {"sent": 0, "deferred": 0}


# time sanity for the sent marker
def test_sent_at_is_utc_now(flusher: Any, db_session: Session) -> None:
    row_id = _seed_reminder(db_session)
    flusher.flush_reminders(db_session.get_bind(), _FakeSender())
    row = db_session.execute(
        Base.metadata.tables["outbox_message"].select().where(
            Base.metadata.tables["outbox_message"].c.id == row_id
        )
    ).fetchone()
    assert row is not None and row.sent_at is not None
    sent_at = row.sent_at if row.sent_at.tzinfo else row.sent_at.replace(tzinfo=UTC)
    assert sent_at <= datetime.now(UTC)
