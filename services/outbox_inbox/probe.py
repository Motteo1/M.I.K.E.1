"""Connectivity probe (task board P2-T11).

Connectivity is detected by opening a TCP connection to a raw IP —
``1.1.1.1:443`` by default — with **no DNS lookup**, so the probe itself
works even when DNS is down.  The probe is injected into the flusher so
tests never open real sockets.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class ProbeResult:
    connected: bool
    transitioned: bool = False  # True when the state flipped vs the previous check


class ConnectivityProbe(Protocol):
    """Structural probe interface: ``check()`` reports current connectivity.

    A Protocol (not a concrete class) so tests and the runtime worker can
    substitute fakes without inheritance; ``ConnectivityProbe`` below is the
    production TCP implementation.
    """

    def check(self) -> ProbeResult: ...


class TcpConnectivityProbe:
    DEFAULT_HOST = "1.1.1.1"
    DEFAULT_PORT = 443

    def __init__(
        self,
        *,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        timeout_s: float = 3.0,
        connect_fn: Callable[[str, int, float], bool] | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout_s = timeout_s
        self._connect = connect_fn if connect_fn is not None else self._socket_connect
        self._last_connected: bool | None = None

    def check(self) -> ProbeResult:
        try:
            connected = self._connect(self._host, self._port, self._timeout_s)
        except OSError:
            connected = False
        transitioned = self._last_connected is not None and connected != self._last_connected
        self._last_connected = connected
        return ProbeResult(connected=connected, transitioned=transitioned)

    @staticmethod
    def _socket_connect(host: str, port: int, timeout: float) -> bool:
        # Raw IP: getaddrinfo is never invoked → no DNS dependency.
        with socket.create_connection((host, port), timeout=timeout):
            return True


__all__ = ["ConnectivityProbe", "ProbeResult"]
