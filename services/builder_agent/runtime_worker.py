"""Builder worker loop (P4-T02 role: ``mike worker --service builder_agent``).

Claims one ``queued`` builder job per tick, executes it through the
orchestrator, and records the outcome (``worker.run_once``). A crash in one
job is recorded as that job's failure and the loop continues — failures are
data, not a dead worker. ``running`` rows left by a previous container are
requeued at startup before the first claim.

The loop is idle (sleeps ``MIKE_BUILDER_WORKER_INTERVAL_S``) while the queue
is empty and stops cleanly on SIGTERM via the runtime's stop event.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from typing import Any

DEFAULT_INTERVAL_S = 5


def _run_fn(engine: Any) -> Any:
    from services.builder_agent.worker import build_run_fn

    return build_run_fn(engine=engine)


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Claim/execute/record until ``stop`` is set."""
    from services.builder_agent.worker import requeue_stale, run_once
    from services.runtime import _build_engine

    interval = int(os.environ.get("MIKE_BUILDER_WORKER_INTERVAL_S", str(interval_s)))
    engine = _build_engine()
    requeued = requeue_stale(engine)
    if requeued:
        print(f"[builder_worker] requeued {requeued} interrupted job(s)", flush=True)
    run = _run_fn(engine)
    while not stop.is_set():
        try:
            worked = run_once(engine, run)
        except Exception as exc:  # DB/wiring failure: keep the loop alive
            print(f"[builder_worker] claim error: {exc}", flush=True)
            worked = False
        if not worked:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=max(1, interval))


__all__ = ["main"]
