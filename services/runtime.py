"""Common container entrypoint for M.I.K.E. Python services (P4-T01).

One module, three roles:

``api``      Runs a FastAPI service under uvicorn. The ASGI app is built by
             each service's ``create_app()`` factory; this module owns the
             process layer: engine/session-factory construction, JWT/secret
             wiring (Docker secrets, §4.8), and the /startup health endpoint
             the compose healthchecks probe (P4-T05).

``worker``   Long-running loop services. Each worker module exposes
             ``async def main(stop: asyncio.Event) -> None``; this module
             runs it with SIGTERM/SIGINT → ``stop`` for graceful shutdown.

``telegram`` Reserved for the Telegram bot's long-polling loop (§3.6) —
             fails fast until the bot wiring lands (P4-T02 compose wiring).

Container status (P4-T01):
  - ``api_gateway``   real  (services.api_gateway.main.create_app)
  - ``docker_proxy``  real  (services.docker_proxy.main.create_app +
                       RealDockerExecutor over the mounted docker.sock)
  - ``debug_trace``   real  (services.debug_trace.api.create_app)
  - ``outbox_inbox``  real  (connectivity-gated flush loop over
                       services.outbox_inbox.pipeline.flush_outbox)
  - every other service: library complete, process wiring pending —
    this entrypoint fails fast with an actionable message instead of
    pretending to run. Tracked on TASK_BOARD P4-T02.

Usage (via the ``mike`` console script defined in pyproject.toml):

    mike api --service api_gateway      [--host 0.0.0.0] [--port 8000]
    mike worker --service outbox_inbox  [--interval 30]

The ``--service`` value is validated against the fixed allowlists below —
never interpolated into ``importlib.import_module`` unfiltered.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import signal
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import uvicorn

if TYPE_CHECKING:
    from fastapi import FastAPI

# ── §1.2 service allowlist ───────────────────────────────────────────────────
#
# Maps the compose-facing service name to the (module, attribute) that yields
# the FastAPI app factory, or the worker module exposing ``main(stop)``.

API_SERVICES: dict[str, tuple[str, str]] = {
    "api_gateway": ("services.api_gateway.main", "create_app"),
    "docker_proxy": ("services.docker_proxy.main", "create_app"),
    "debug_trace": ("services.debug_trace.api", "create_app"),
}

WORKER_SERVICES: dict[str, str] = {
    "outbox_inbox": "services.outbox_inbox.runtime_worker",
}

# Library-complete services whose long-running process wiring is pending
# (compose wiring tracked in TASK_BOARD P4-T02).
PENDING_SERVICES: frozenset[str] = frozenset(
    {
        "knowledge_bank",
        "self_diagnostic",
        "search_notification",
        "telegram_bot",
        "builder_agent",
        "calendar_service",
        "task_service",
        "analytics_service",
        "knowledge_graph",
        "document_generator",
        "code_review",
        "agent_planner",
        "personalization",
    }
)

_ALL_SERVICES = frozenset(API_SERVICES) | frozenset(WORKER_SERVICES) | PENDING_SERVICES

# Docker secrets mount point (§4.8); module constant so tests can redirect it.
RUN_SECRETS_DIR = Path("/run/secrets")


# ── configuration (§4.8: secrets via Docker secret files, never env values) ──


def _secret(name: str) -> str:
    """Read a Docker secret: /run/secrets/<name> first, MIKE_<name> env fallback."""
    mount = RUN_SECRETS_DIR / name
    if mount.is_file():
        value = mount.read_text(encoding="utf-8").strip()
        if value:
            return value
    value = os.environ.get(f"MIKE_{name.upper()}", "")
    if not value:
        raise SystemExit(
            f"required secret '{name}' not provided "
            f"(expected /run/secrets/{name} or MIKE_{name.upper()})"
        )
    return value


def _database_url() -> str:
    """Asyncpg DSN for the service containers (§2: PostgreSQL 16)."""
    return _secret("database_url")


def _build_engine() -> Any:
    """Synchronous SQLAlchemy engine against PostgreSQL (psycopg driver)."""
    from sqlalchemy import create_engine

    url = _database_url()
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(url, pool_pre_ping=True, future=True)


def _build_session_factory() -> Any:
    """Synchronous session factory backed by ``_build_engine``."""
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=_build_engine(), expire_on_commit=False, future=True)


def _build_jwt_manager() -> Any:
    """JWTManager from the mounted RSA keypair secrets (§4.8)."""
    from cryptography.hazmat.primitives import serialization

    from mike_common.security.jwt_manager import JWTManager

    private_pem = _secret("jwt_private_key").encode("utf-8")
    public_pem = _secret("jwt_public_key").encode("utf-8")
    # Round-trip through cryptography to fail fast on malformed keys.
    serialization.load_pem_private_key(private_pem, password=None)
    serialization.load_pem_public_key(public_pem)
    return JWTManager(private_key_pem=private_pem, public_key_pem=public_pem)


def _add_startup_health(app: FastAPI, service: str) -> None:
    """Add the /startup health endpoint all P4-T05 probes hit."""

    @app.get("/startup")
    def _startup() -> dict[str, str]:  # pragma: no cover - trivial handler
        return {"status": "ok", "service": service}


# ── role runners ─────────────────────────────────────────────────────────────


def _run_api(service: str, host: str, port: int) -> None:
    module_name, attr = API_SERVICES[service]
    module = importlib.import_module(module_name)
    factory = getattr(module, attr)

    if service == "docker_proxy":
        from mike_common.security.service_tokens import ServiceTokenMinter
        from services.docker_proxy.real_executor import RealDockerExecutor

        secret = _secret("docker_proxy_token_secret")
        minter = ServiceTokenMinter(secret=secret)
        app = factory(
            db_session_factory=_build_session_factory(),
            service_minter=minter,
            executor=RealDockerExecutor(),
        )
    elif service == "api_gateway":
        app = factory(
            db_session_factory=_build_session_factory(),
            jwt_manager=_build_jwt_manager(),
        )
    else:  # debug_trace
        app = factory(db_session_factory=_build_session_factory())

    _add_startup_health(app, service)
    uvicorn.run(app, host=host, port=port, log_level="info")


def _run_worker(service: str, interval: int) -> int:
    """Run a worker in this (main) thread, exiting on SIGTERM/SIGINT."""
    stop = asyncio.Event()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        return _run_worker_loop(service, interval, stop)
    finally:
        loop.close()
        asyncio.set_event_loop(None)


def _run_worker_loop(service: str, interval: int, stop: asyncio.Event) -> int:
    """Run ``main(stop, interval_s=...)`` until ``stop`` is set (testable seam)."""
    module_name = WORKER_SERVICES[service]
    module = importlib.import_module(module_name)
    main_fn = getattr(module, "main", None)
    if main_fn is None:
        raise SystemExit(f"{module_name} does not expose main(stop)")
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main_fn(stop, interval_s=interval))
    return 0


def _refuse_pending(service: str, role: str) -> None:
    raise SystemExit(
        f"service '{service}' has no container entrypoint yet: the library "
        f"(services.{service}) is complete, but its {role} process wiring is "
        "pending — see TASK_BOARD P4-T02 (docker-compose service placement). "
        f"Available {role} services: "
        f"{sorted(API_SERVICES if role == 'api' else WORKER_SERVICES)}"
    )


# ── CLI ──────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mike", description="M.I.K.E. service runtime")
    sub = parser.add_subparsers(dest="role", required=True)

    api = sub.add_parser("api", help="Run a FastAPI service under uvicorn")
    api.add_argument("--service", required=True, choices=sorted(_ALL_SERVICES))
    api.add_argument("--host", default="0.0.0.0")
    api.add_argument("--port", type=int, default=8000)

    worker = sub.add_parser("worker", help="Run a long-running loop worker")
    worker.add_argument("--service", required=True, choices=sorted(_ALL_SERVICES))
    worker.add_argument(
        "--interval", type=int, default=30, help="Loop interval hint in seconds"
    )

    args = parser.parse_args(argv)

    if args.role == "api":
        if args.service not in API_SERVICES:
            _refuse_pending(args.service, "api")
        _run_api(args.service, args.host, args.port)
        return 0

    if args.service not in WORKER_SERVICES:
        _refuse_pending(args.service, "worker")
    return _run_worker(args.service, args.interval)


if __name__ == "__main__":
    sys.exit(main())
