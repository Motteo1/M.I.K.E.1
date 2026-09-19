"""Approval-gated email send pipeline (§4.7 email send audited).

Wires the OutboxMessage persistence layer to the SmtpFlusher + ConnectivityProbe:

    draft (row inserted after approval) → flush (connectivity-gated)
    → per-message status update (sent / retry-scheduled / exhausted)
    → audit_log row per send outcome (§4.7 "email send").

The flusher/probe are injectable so this stays air-gap testable; only plain
SQLAlchemy Core rows are touched (works on the SQLite harness and Postgres).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from services.outbox_inbox.flusher import SmtpFlusher

# ── Draft → outbox row ───────────────────────────────────────────────────────


def enqueue_email(
    engine: Engine,
    *,
    user_id: str,
    recipient: str,
    subject: str,
    body: str,
    approval_id: str | None = None,
) -> str:
    """Insert a pending outbox_message row; returns its id (UUID str)."""
    from mike_common.db import Base

    message_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["outbox_message"]
            .insert()
            .values(
                id=message_id,
                user_id=uuid.UUID(user_id),
                recipient=recipient,
                subject=subject,
                body=body,
                status="pending",
                approval_id=uuid.UUID(approval_id) if approval_id else None,
            )
        )
    return str(message_id)


# ── Flush + persist + audit ──────────────────────────────────────────────────


def _audit_send(
    conn: Any,
    *,
    message_id: str,
    recipient: str,
    subject: str,
    result: str,
    attempts: int,
    last_error: str | None,
) -> None:
    """Append one immutable audit_log row for a send outcome (§4.7)."""
    from mike_common.db import Base

    conn.execute(
        Base.metadata.tables["audit_log"]
        .insert()
        .values(
            actor="outbox_inbox",
            actor_type="service",
            action="email.send",
            target=f"outbox:{message_id}:{recipient}",
            **{"metadata": {
                "subject": subject,
                "attempts": attempts,
                "last_error": last_error,
            }},
            result=result,
        )
    )


def _audit_defer(conn: Any, *, count: int) -> None:
    """Append one immutable audit_log row for a connectivity deferral (§4.7)."""
    from mike_common.db import Base

    conn.execute(
        Base.metadata.tables["audit_log"]
        .insert()
        .values(
            actor="outbox_inbox",
            actor_type="service",
            action="email.defer",
            target=f"outbox:deferred:{count}",
            **{"metadata": {"reason": "connectivity_probe_down", "deferred": count}},
            result="success",
        )
    )


def flush_outbox(
    engine: Engine,
    *,
    flusher: SmtpFlusher,
) -> dict[str, Any]:
    """Flush all pending outbox rows; persist statuses + audit outcomes.

    Returns a summary dict with per-outcome id lists (mirrors FlushResult).
    """
    from mike_common.db import Base
    from services.outbox_inbox.flusher import FlushResult

    outbox = Base.metadata.tables["outbox_message"]

    with engine.begin() as conn:
        rows = conn.execute(
            select(
                outbox.c.id,
                outbox.c.recipient,
                outbox.c.subject,
                outbox.c.body,
                outbox.c.attempts,
            )
            .where(outbox.c.status == "pending")
            .order_by(outbox.c.created_at)
        ).fetchall()

    if not rows:
        result = FlushResult()
    else:
        result = flusher.flush_batch(
            [
                {
                    "id": str(r.id),
                    "recipient": r.recipient,
                    "subject": r.subject,
                    "body": r.body,
                    "attempts": int(r.attempts or 0),
                }
                for r in rows
            ]
        )

    def _error_for(row_id: str) -> str | None:
        """Flusher errors are prefixed with the row id."""
        for err in result.errors:
            if err.startswith(f"{row_id}: "):
                return err.removeprefix(f"{row_id}: ")
        return None

    sent_ids: list[str] = []
    failed_ids: list[str] = []
    exhausted_ids: list[str] = []
    deferred_ids: list[str] = []

    with engine.begin() as conn:
        for r in rows:
            row_id = str(r.id)
            if row_id in result.sent_ids:
                conn.execute(
                    outbox.update()
                    .where(outbox.c.id == r.id)
                    .values(status="sent", sent_at=datetime.now(UTC), last_error=None)
                )
                _audit_send(
                    conn,
                    message_id=row_id,
                    recipient=r.recipient,
                    subject=r.subject,
                    result="success",
                    attempts=int(r.attempts or 0) + 1,
                    last_error=None,
                )
                sent_ids.append(row_id)
            elif row_id in result.exhausted_ids:
                conn.execute(
                    outbox.update()
                    .where(outbox.c.id == r.id)
                    .values(
                        status="failed",
                        last_error=_error_for(row_id) or "max attempts exhausted",
                    )
                )
                _audit_send(
                    conn,
                    message_id=row_id,
                    recipient=r.recipient,
                    subject=r.subject,
                    result="failure",
                    attempts=int(r.attempts or 0),
                    last_error="max attempts exhausted",
                )
                exhausted_ids.append(row_id)
            elif row_id in result.failed_ids:
                attempts = int(r.attempts or 0) + 1
                conn.execute(
                    outbox.update()
                    .where(outbox.c.id == r.id)
                    .values(status="pending", attempts=attempts, last_error=_error_for(row_id))
                )
                _audit_send(
                    conn,
                    message_id=row_id,
                    recipient=r.recipient,
                    subject=r.subject,
                    result="failure",
                    attempts=attempts,
                    last_error=_error_for(row_id),
                )
                failed_ids.append(row_id)
            else:
                # Connectivity-gated: the whole batch was deferred, stays pending.
                deferred_ids.append(row_id)

        if deferred_ids and not sent_ids and not failed_ids and not exhausted_ids:
            # §4.7: an offline deferral is an email-queue outcome worth auditing.
            _audit_defer(conn, count=len(deferred_ids))

    return {
        "sent": result.sent,
        "failed": result.failed,
        "deferred": result.deferred,
        "sent_ids": sent_ids,
        "failed_ids": failed_ids,
        "exhausted_ids": exhausted_ids,
        "deferred_ids": deferred_ids,
        "errors": list(result.errors),
        "next_attempt_delays": list(result.next_attempt_delays),
    }


__all__ = ["enqueue_email", "flush_outbox"]
