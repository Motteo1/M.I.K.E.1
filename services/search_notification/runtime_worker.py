"""Search & Notification worker loop (P4-T02 container entrypoint).

Wires the §2.10 connectivity-aware outbox into a long-running process:

    every MIKE_SEARCH_INTERVAL_S seconds:
      1. ``TcpConnectivityProbe`` — raw-IP check (no DNS dependency, §2.11)
      2. probe result gates whether queued notifications flush (search-net
         is the only egress path; offline defers without consuming attempts)

The transport posts to the n8n notification webhook (``MIKE_SEARCH_TRANSPORT_URL``
env; non-secret config) — a bad transport never kills the loop (failures are
data: the outbox tracks attempts/backoff, not crashes).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from typing import Any

from services.outbox_inbox.probe import TcpConnectivityProbe
from services.search_notification.outbox import OutboxQueue

DEFAULT_INTERVAL_S = 300


class _HttpTransport:
    """Minimal §2.10 transport: POST the payload to the configured URL."""

    def __init__(self, url: str) -> None:
        self._url = url

    def deliver(self, payload: str) -> bool:
        try:
            import httpx

            response = httpx.post(self._url, content=payload, timeout=30.0)
            return response.status_code < 500
        except Exception:
            return False


def _outbox_queue() -> OutboxQueue:
    url = os.environ.get(
        "MIKE_SEARCH_TRANSPORT_URL", "http://n8n:5678/webhook/mike-notify"
    )
    probe = TcpConnectivityProbe()
    return OutboxQueue(
        transport=_HttpTransport(url),
        connected=probe.check().connected,
    )


def _engine_for_worker() -> Any:
    from services.runtime import _build_engine

    return _build_engine()


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Connectivity-gated flush loop; exits when ``stop`` is set."""
    interval = int(os.environ.get("MIKE_SEARCH_INTERVAL_S", str(interval_s)))
    queue: OutboxQueue | None = None
    while not stop.is_set():
        try:
            if queue is None:
                queue = _outbox_queue()
            probe = TcpConnectivityProbe()
            connected = probe.check().connected
            queue.set_connected(connected)
            if connected and queue.pending_count:
                flushed = queue.flush()
                print(f"[search_notification] flushed={flushed}", flush=True)
        except Exception as exc:
            print(f"[search_notification] cycle error: {exc}", flush=True)
            queue = None  # rebuild transport next cycle
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


__all__ = ["main"]
