"""Health endpoint server for worker/keepalive container roles (P4-T05).

The compose healthchecks probe ``GET /startup`` on every mike/* container
(P4-T02 contract).  API roles serve it through FastAPI; workers and
keepalive loops previously had no HTTP surface at all, so their probes
could never succeed.  This module provides a minimal threaded
``ThreadingHTTPServer`` that answers ``/startup`` (and ``/healthz``) with
the same JSON shape as the API role, binds to 127.0.0.1 only (the probe
never leaves the container — loopback keeps the endpoint invisible to the
zero-trust networks), and shuts down cleanly on stop.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_HEALTH_PORT = 8000


class _HealthHandler(BaseHTTPRequestHandler):
    """Answers /startup and /healthz with {"status": "ok", "service": ...}."""

    server: _HealthServer  # narrowed type

    def do_GET(self) -> None:
        if self.path.split("?")[0] in ("/startup", "/healthz"):
            body = json.dumps(
                {"status": "ok", "service": self.server.service_name}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def log_message(self, format: str, *args: object) -> None:
        """Silence per-request stderr noise inside containers."""


class _HealthServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying the service name for the handler."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, service_name: str, port: int) -> None:
        self.service_name = service_name
        super().__init__(("127.0.0.1", port), _HealthHandler)


class HealthEndpoint:
    """Background /startup endpoint for non-API container roles.

    ``start()`` binds the listener and serves in a daemon thread; ``stop()``
    shuts the server down and joins the thread.  Binding failures (port
    already in use) raise at start() time so the container fails fast
    instead of silently probing an absent endpoint.
    """

    def __init__(self, service_name: str, port: int = _HEALTH_PORT) -> None:
        self._service_name = service_name
        self._port = port
        self._server: _HealthServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        """The bound port; with port=0 this is the OS-assigned ephemeral port."""
        if self._server is not None:
            return int(self._server.server_address[1])
        return self._port

    def start(self) -> None:
        self._server = _HealthServer(self._service_name, self._port)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name=f"mike-health-{self._service_name}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> HealthEndpoint:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()
