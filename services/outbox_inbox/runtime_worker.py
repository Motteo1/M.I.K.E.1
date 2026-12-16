"""Outbox/Inbox worker loop (P4-T01 container entrypoint).

Wires the §3.5 delivery pipeline into a long-running process:

    every MIKE_FLUSH_INTERVAL_S seconds:
      1. ``ConnectivityProbe`` — raw-IP TCP check (no DNS dependency, §2.11)
      2. ``flush_outbox`` — probe-gated batch flush; status persistence +
         §4.7 audit rows are handled entirely by the pipeline
         (offline → single ``email.defer`` audit row, no attempt consumed)
      3. §8.1 event trigger — when a user has ≥ MIKE_TRIAGE_EVENT_THRESHOLD
         (default 3) unprocessed ``inbox_message`` rows since the last
         triage, run ``mike.inbox_triage`` in-process instead of waiting
         for the next n8n cron slot. Proposals only (§8.1): the run creates
         one approval batch per user; nothing is ever sent.

The SMTP transport is created lazily per cycle from the ``smtp_host``/
``smtp_port`` secrets so a bad transport never kills the loop (§4.7:
transport failures are data — attempts + backoff — not crashes). The same
rule governs the triage trigger: a failed run leaves the rows unprocessed
and the next cycle re-evaluates, never crashing the worker.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import smtplib
from typing import TYPE_CHECKING, Any

from mike_common.db import Base  # registers every table incl. inbox_message
from services.outbox_inbox.flusher import SmtpFlusher
from services.outbox_inbox.pipeline import flush_outbox
from services.outbox_inbox.probe import TcpConnectivityProbe

if TYPE_CHECKING:
    from collections.abc import Callable

DEFAULT_INTERVAL_S = 30

#: §8.1 event trigger: unprocessed-inbox count that fires a triage run.
DEFAULT_TRIAGE_EVENT_THRESHOLD = 3


class _SecretSmtpClient:
    """Minimal SmtpClient over smtplib, configured from Docker secrets."""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port

    def send(self, recipient: str, subject: str, body: str) -> None:
        with smtplib.SMTP(self._host, self._port, timeout=30) as smtp:
            smtp.sendmail(
                from_addr=os.environ.get("MIKE_SMTP_FROM", "mike@localhost"),
                to_addrs=[recipient],
                msg=f"Subject: {subject}\r\n\r\n{body}".encode(),
            )


def _smtp_flusher() -> SmtpFlusher:
    from services.runtime import _secret

    client = _SecretSmtpClient(
        host=_secret("smtp_host"),
        port=int(_secret("smtp_port")),
    )
    return SmtpFlusher(smtp_client=client, probe=TcpConnectivityProbe())


def _engine_for_worker() -> Any:
    from services.runtime import _build_engine

    return _build_engine()


def _triage_event_threshold() -> int:
    """§8.1 threshold from MIKE_TRIAGE_EVENT_THRESHOLD (0 disables the trigger).

    Garbage and negative values fall back to the documented default of 3
    rather than silently disabling or zeroing the trigger.
    """
    raw = os.environ.get(
        "MIKE_TRIAGE_EVENT_THRESHOLD", str(DEFAULT_TRIAGE_EVENT_THRESHOLD)
    )
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_TRIAGE_EVENT_THRESHOLD
    if value < 0:
        return DEFAULT_TRIAGE_EVENT_THRESHOLD
    return value


def _unprocessed_inbox_by_user(engine: Any) -> dict[str, int]:
    """Unprocessed ``inbox_message`` counts per owner (§8.1 "since last run").

    Triage marks every processed row ``processed=True``/``triaged_at``, so
    ``processed IS FALSE`` is exactly "new since the last triage run".
    """
    from sqlalchemy import func, select

    inbox = Base.metadata.tables["inbox_message"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(inbox.c.user_id, func.count())
            .where(inbox.c.processed.is_(False))
            .group_by(inbox.c.user_id)
        ).fetchall()
    return {str(user_id): int(count) for user_id, count in rows}


def _run_event_triage(engine: Any) -> None:
    """§8.1 event trigger: triage per user above the threshold (proposals only)."""
    from services.outbox_inbox.triage import TriageError, run_triage
    from services.runtime import _phase7_llm_seam

    threshold = _triage_event_threshold()
    if threshold == 0:
        return
    counts = _unprocessed_inbox_by_user(engine)
    if not counts:
        return
    llm_seam: Callable[[str], str] | None = _phase7_llm_seam()
    for user_id, count in counts.items():
        if count < threshold:
            continue
        try:
            result = run_triage(engine, user_id=user_id, llm_draft_seam=llm_seam)
        except TriageError as exc:
            print(
                f"[outbox_inbox] event triage rejected for user {user_id[:8]}: {exc}",
                flush=True,
            )
            continue
        print(
            f"[outbox_inbox] §8.1 event triage: user={user_id[:8]} "
            f"unprocessed={count} processed={result['processed']} "
            f"batch={result['batch_id']}",
            flush=True,
        )


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Flush loop; exits when ``stop`` is set (SIGTERM/SIGINT → runtime.py)."""
    interval = int(
        os.environ.get("MIKE_FLUSH_INTERVAL_S", str(interval_s))
    )
    engine = _engine_for_worker()
    while not stop.is_set():
        try:
            flusher = _smtp_flusher()
            summary: dict[str, Any] = flush_outbox(engine, flusher=flusher)
            if summary.get("sent") or summary.get("failed") or summary.get("deferred"):
                print(
                    f"[outbox_inbox] sent={summary.get('sent', 0)} "
                    f"failed={summary.get('failed', 0)} "
                    f"deferred={summary.get('deferred', 0)}",
                    flush=True,
                )
        except Exception as exc:
            print(f"[outbox_inbox] flush cycle error: {exc}", flush=True)
        # §8.1 event trigger — off the event loop so a slow LLM draft seam
        # never blocks SIGTERM handling or the next flush cycle.
        try:
            await asyncio.to_thread(_run_event_triage, engine)
        except Exception as exc:
            print(f"[outbox_inbox] triage trigger error: {exc}", flush=True)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


__all__ = ["main"]
