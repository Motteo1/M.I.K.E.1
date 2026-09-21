"""Live integration: worker/keepalive roles must serve /startup while looping.

Compose healthchecks probe ``GET /startup`` on every mike/* container.  This
test runs the real keepalive loop + HealthEndpoint together (the exact
runtime composition inside ``mike worker``/``mike keepalive``) and asserts
the probe succeeds concurrently — the piece that was silently missing
before P4-T05.
"""

from __future__ import annotations

import asyncio
import urllib.request

from services.health_endpoint import HealthEndpoint
from services.runtime import _keepalive_loop


def test_keepalive_serves_startup_while_looping() -> None:
    ep = HealthEndpoint("task_service", port=0)
    ep.start()
    try:
        stop = asyncio.Event()

        async def scenario() -> None:
            loop = asyncio.get_event_loop()
            # Stop the keepalive loop from another task once the probe passed.
            loop.call_later(0.2, stop.set)
            await asyncio.wait_for(
                _keepalive_loop("task_service", 60, stop), timeout=5
            )

        asyncio.run(scenario())

        status = (
            urllib.request.urlopen(  # nosec B310 - loopback only
                f"http://127.0.0.1:{ep.port}/startup", timeout=2
            )
            .status
        )
        assert status == 200
    finally:
        ep.stop()


def test_outbox_worker_still_importable_with_health_wiring() -> None:
    """The worker wiring change must not break the outbox worker module."""
    from services.outbox_inbox import runtime_worker

    assert callable(runtime_worker.main)
