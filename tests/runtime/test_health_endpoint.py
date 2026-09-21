"""P4-T05 health-endpoint contract for worker/keepalive container roles.

Compose healthchecks probe ``GET /startup`` on every mike/* container, but
only API roles previously served HTTP.  These tests lock the minimal
threaded endpoint that workers/keepalives now serve on loopback.
"""

from __future__ import annotations

import socket
import urllib.error
import urllib.request
from typing import TYPE_CHECKING

import pytest

from services.health_endpoint import HealthEndpoint

if TYPE_CHECKING:

    from collections.abc import Generator


@pytest.fixture()
def endpoint() -> Generator[HealthEndpoint, None, None]:
    ep = HealthEndpoint("test_service", port=0)
    ep.start()
    yield ep
    ep.stop()


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=2) as resp:  # nosec B310 - loopback only
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_startup_serves_200_with_service_name(endpoint: HealthEndpoint) -> None:
    status, body = _get(f"http://127.0.0.1:{endpoint.port}/startup")
    assert status == 200
    assert '"status": "ok"' in body.replace(" ", " ") or '"status":"ok"' in body
    assert "test_service" in body


def test_healthz_alias_also_served(endpoint: HealthEndpoint) -> None:
    status, _ = _get(f"http://127.0.0.1:{endpoint.port}/healthz")
    assert status == 200


def test_unknown_paths_return_404(endpoint: HealthEndpoint) -> None:
    status, _ = _get(f"http://127.0.0.1:{endpoint.port}/elsewhere")
    assert status == 404


def test_binds_loopback_only() -> None:
    """The endpoint must never be reachable off-container."""
    ep = HealthEndpoint("bind_check", port=0)
    ep.start()
    try:
        server = ep._server
        assert server is not None
        host, _port = server.server_address[:2]
        assert host == "127.0.0.1", f"health endpoint bound to {host!r}, must be loopback"
    finally:
        ep.stop()


def test_stop_releases_port() -> None:
    ep = HealthEndpoint("lifecycle", port=0)
    ep.start()
    ep.stop()
    # A fresh bind on an ephemeral port must succeed (no lingering listener).
    probe = socket.socket()
    try:
        probe.settimeout(0.5)
        assert probe.connect_ex(("127.0.0.1", ep.port)) != 0, (
            "port still accepting connections after stop()"
        )
    finally:
        probe.close()


def test_port_conflict_fails_fast() -> None:
    ep1 = HealthEndpoint("first", port=0)
    ep1.start()
    try:
        ep2 = HealthEndpoint("second", port=ep1.port)
        with pytest.raises(OSError):
            ep2.start()
    finally:
        ep1.stop()


def test_context_manager_lifecycle() -> None:
    with HealthEndpoint("ctx", port=0) as ep:
        status, _ = _get(f"http://127.0.0.1:{ep.port}/startup")
        assert status == 200
    probe = socket.socket()
    try:
        probe.settimeout(0.5)
        assert probe.connect_ex(("127.0.0.1", ep.port)) != 0
    finally:
        probe.close()
