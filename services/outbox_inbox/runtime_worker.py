"""Outbox/Inbox worker loop (P4-T01 container entrypoint).

Wires the §3.5 delivery pipeline into a long-running process:

    every MIKE_FLUSH_INTERVAL_S seconds:
      1. ``ConnectivityProbe`` — raw-IP TCP check (no DNS dependency, §2.11)
      2. ``flush_outbox`` — probe-gated batch flush; status persistence +
         §4.7 audit rows are handled entirely by the pipeline
         (offline → single ``email.defer`` audit row, no attempt consumed)

The SMTP transport is created lazily per cycle from the ``smtp_host``/
``smtp_port`` secrets so a bad transport never kills the loop (§4.7:
transport failures are data — attempts + backoff — not crashes).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import smtplib
from typing import Any

from mike_common.db import Base  # noqa: F401  (registers all tables)
from services.outbox_inbox.flusher import SmtpFlusher
from services.outbox_inbox.pipeline import flush_outbox
from services.outbox_inbox.probe import TcpConnectivityProbe

DEFAULT_INTERVAL_S = 30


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
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


__all__ = ["main"]
