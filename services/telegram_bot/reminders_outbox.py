"""Telegram reminder flusher over the durable outbox (P6-T02).

Reminders persisted by ``calendar_service.reminders.OutboxReminderQueue`` land
in ``outbox_message`` tagged ``telegram:<chat_id>``. The telegram worker calls
``flush_reminders`` each cycle:

- pending telegram rows are delivered via the injected ``send`` callable and
  marked ``sent`` with a timestamp;
- a failed send keeps the row ``pending`` and does NOT consume attempts
  (defer ≠ fail, §4.9 — connectivity outages are not failures);
- email rows are never touched here (the SMTP flusher owns them);
- sent rows are never re-sent.

The worker passes a ``send`` backed by the Bot API handle; tests inject a
recording callable.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Engine

TELEGRAM_PREFIX = "telegram:"


def pending_telegram_rows(conn: Any) -> list[Any]:
    from mike_common.db import Base

    table = Base.metadata.tables["outbox_message"]
    rows: list[Any] = conn.execute(
        select(table)
        .where(table.c.status == "pending")
        .where(table.c.recipient.like(f"{TELEGRAM_PREFIX}%"))
        .order_by(table.c.created_at)
    ).fetchall()
    return rows


def mark_sent(conn: Any, row_id: Any, when: datetime) -> None:
    from mike_common.db import Base

    table = Base.metadata.tables["outbox_message"]
    conn.execute(
        table.update()
        .where(table.c.id == row_id)
        .values(status="sent", sent_at=when)
    )


def flush_reminders(
    engine: Engine,
    send: Callable[[str, str, str], bool],
) -> dict[str, int]:
    """Deliver pending telegram reminder rows; returns a sent/deferred summary.

    ``send(recipient, subject, body) -> bool`` — the recipient is passed as
    the bare chat id (the ``telegram:`` tag is routing metadata, stripped
    before delivery).
    """
    from mike_common.db import Base

    now = datetime.now(UTC)
    sent = 0
    deferred = 0
    with engine.begin() as conn:
        for row in pending_telegram_rows(conn):
            chat_id = str(row.recipient).removeprefix(TELEGRAM_PREFIX)
            try:
                send(chat_id, row.subject, row.body)
            except Exception:
                deferred += 1
                continue
            mark_sent(conn, row.id, now)
            sent += 1
    table = Base.metadata.tables["outbox_message"]
    if deferred:
        # §4.9: a deferred row records the attempt without consuming it —
        # attempts only count when a real send was rejected after connecting.
        with engine.begin() as conn:
            for row in pending_telegram_rows(conn):
                if str(row.recipient).startswith(TELEGRAM_PREFIX):
                    conn.execute(
                        table.update()
                        .where(table.c.id == row.id)
                        .values(last_error="telegram send deferred (offline or failed)")
                    )
    return {"sent": sent, "deferred": deferred}


__all__ = ["TELEGRAM_PREFIX", "flush_reminders", "mark_sent", "pending_telegram_rows"]
