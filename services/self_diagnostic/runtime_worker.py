"""Self-Diagnostic worker loop (P4-T02, §2.12).

Runs the §2.12 scheduled diagnostic cycle as a long-running process:

    every MIKE_DIAG_INTERVAL_S seconds (default 6h):
      DiagnosticAgent.run(session, trigger="scheduled", ...) →
        pylint + bandit scan → diagnostic_run row → (Tier 3 gated)
        patch proposals land in system_patch (never auto-applied §4.3)

Scanner subprocesses are provided by the harness; failure of one cycle is
logged and the loop continues (failures are data, not crashes).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
from typing import Any

DEFAULT_INTERVAL_S = 6 * 3600

SCAN_TARGETS = ("services/api_gateway", "services/knowledge_bank")


def _agent() -> Any:
    from services.self_diagnostic.service import DiagnosticAgent

    return DiagnosticAgent()


def _engine_for_worker() -> Any:
    from services.runtime import _build_engine

    return _build_engine()


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Scheduled diagnostic cycle; exits when ``stop`` is set."""
    interval = int(os.environ.get("MIKE_DIAG_INTERVAL_S", str(interval_s)))
    engine = _engine_for_worker()
    agent = _agent()
    while not stop.is_set():
        try:
            from sqlalchemy.orm import sessionmaker

            factory = sessionmaker(bind=engine, expire_on_commit=False)
            session = factory()
            try:
                record = agent.run(
                    session,
                    trigger="scheduled",
                    services=list(SCAN_TARGETS),
                    scanners=["pylint", "bandit"],
                )
                print(
                    f"[self_diagnostic] run={record.id} "
                    f"status={record.overall_status} "
                    f"findings={record.total_findings}",
                    flush=True,
                )
            finally:
                session.close()
        except Exception as exc:
            print(f"[self_diagnostic] cycle error: {exc}", flush=True)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)


__all__ = ["main"]
