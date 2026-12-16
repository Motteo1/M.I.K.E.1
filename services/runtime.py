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
             runs via the ``worker`` role against the python-telegram-bot
             long-polling loop (P4-T02).

Container status (P4-T02):
  - API services:  api_gateway, docker_proxy, debug_trace, knowledge_bank,
    document_generator (real create_app factories)
  - Workers:       outbox_inbox, search_notification, telegram_bot,
    self_diagnostic, calendar_service, builder_agent (claims queued jobs)
  - Keepalive:     task_service, analytics_service, code_review,
    personalization, knowledge_graph, agent_planner (library invoked via
    API GW/n8n)

Usage (via the ``mike`` console script defined in pyproject.toml):

    mike api --service api_gateway      [--host 0.0.0.0] [--port 8000]
    mike worker --service outbox_inbox  [--interval 30]

The ``--service`` value is validated against the fixed allowlists below —
never interpolated into ``importlib.import_module`` unfiltered.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import os
import signal
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import uvicorn

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

    from services.knowledge_bank.curator import SimilarityFn

# ── §1.2 service allowlist ───────────────────────────────────────────────────────
#
# Maps the compose-facing service name to the (module, attribute) that yields
# the FastAPI app factory, or the worker module exposing ``main(stop)``.

API_SERVICES: dict[str, tuple[str, str]] = {
    "api_gateway": ("services.api_gateway.main", "create_app"),
    "docker_proxy": ("services.docker_proxy.main", "create_app"),
    "debug_trace": ("services.debug_trace.api", "create_app"),
    # P4-T02: knowledge-bank + document-generator get real FastAPI surfaces.
    "knowledge_bank": ("services.knowledge_bank.api", "create_app"),
    "document_generator": ("services.document_generator.api", "create_app"),
}

WORKER_SERVICES: dict[str, str] = {
    "builder_agent": "services.builder_agent.runtime_worker",
    "outbox_inbox": "services.outbox_inbox.runtime_worker",
    # P4-T02 long-running loop services.
    "search_notification": "services.search_notification.runtime_worker",
    "telegram_bot": "services.telegram_bot.runtime_worker",
    "self_diagnostic": "services.self_diagnostic.runtime_worker",
    "calendar_service": "services.calendar_service.runtime_worker",
}

# Library-complete services whose containers run an idle keepalive worker:
# their libraries are stateless domain logic invoked through the API GW / n8n
# (process wiring tracked until P4-T07 wires n8n callbacks).
KEEPALIVE_SERVICES: frozenset[str] = frozenset(
    {
        "task_service",
        "analytics_service",
        "code_review",
        # Request-driven compute (n8n/API GW invokes per job, P4-T07 wiring):
        "knowledge_graph",
        "agent_planner",
    }
)

_ALL_SERVICES = (
    frozenset(API_SERVICES) | frozenset(WORKER_SERVICES) | KEEPALIVE_SERVICES
)

# Docker secrets mount point (§4.8); module constant so tests can redirect it.
# MIKE_SECRETS_DIR lets the init stage copy the §4.8 files to a runtime-owned
# staging dir on file-share-first hosts (Docker Desktop/virtiofs presents the
# per-file secret mounts as root-owned 0600 — see the entrypoint privilege
# staging block); on a Linux daemon the default path applies unchanged.
RUN_SECRETS_DIR = Path(os.environ.get("MIKE_SECRETS_DIR", "/run/secrets"))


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
    """Synchronous SQLAlchemy engine against PostgreSQL (psycopg driver).

    Robustness item 5: delegates to the shared hardened factory so every
    service engine gets pool pre-ping/recycling bounds, a bounded TCP
    connect timeout, transient-connect retry, and the same dialect
    hardening everywhere. The consent flag is explicit here because the
    DSN comes from the mounted ``database_url`` secret (§4.8).
    """
    from mike_common.db import create_hardened_engine

    return create_hardened_engine(
        _database_url(), allow_real_postgres=True, future=True
    )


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


# ── role runners ─────────────────────────────────────────────────────────────────


def _phase7_llm_seam() -> Callable[[str], str] | None:
    """One shared Ollama prompt seam for the Phase 7 agent surfaces.

    ``create_app`` exposes ``triage_llm_fn`` / ``research_llm_fn`` /
    ``decision_llm_fn`` seams, but nothing supplied them, so every Phase 7
    agent answered with its deterministic fallback even with
    ``MIKE_OLLAMA_URL`` set. This adapter hands all three the same local
    model the chat path uses (§8.1 reply drafting, §8.5 sub-query
    decomposition, §8.6 "fresh perspective"), leading with the §4.4
    Layer-2 hardening prompt like ``build_messages`` does.

    ``None`` (no ``MIKE_OLLAMA_URL``) keeps the honest offline fallbacks.
    A model failure degrades to ``""`` so each agent's existing no-output
    handling applies — triage drafts fall back to "insufficient context",
    research keeps deterministic sub-queries, decisions omit the optional
    perspective — instead of surfacing a 500.
    """
    from mike_common.security.prompt_injection import SYSTEM_PROMPT_HARDENING
    from services.api_gateway.llm import ChatLLMError, build_chat_llm_from_env

    client = build_chat_llm_from_env()
    if client is None:
        return None

    def _prompt_fn(prompt: str) -> str:
        try:
            completion = client.complete(
                [
                    {"role": "system", "content": SYSTEM_PROMPT_HARDENING},
                    {"role": "user", "content": prompt},
                ]
            )
        except ChatLLMError:
            return ""  # honest degradation: the agents' fallbacks answer
        return completion.text

    return _prompt_fn


def _curation_similarity_seam() -> SimilarityFn | None:
    """Chroma-backed duplicates seam for the KB curator (§8.3).

    The curator's duplicates detector needs pairwise similarity; production
    runs in the gateway process, which shares knowledge-net with the Chroma
    container (§4.1), so the seam talks to the same ``knowledge_bank``
    collection the KB service indexes into. chromadb validates the server at
    client construction, so everything — client, collection, query — happens
    lazily inside the seam call: gateway startup gains no Chroma boot
    dependency, and any failure (unreachable server, collection error)
    degrades to an empty candidate list — the detector reports nothing
    rather than guessing (offline contract), and the other three detectors
    keep working.
    """
    from services.knowledge_bank.curator import (
        CHROMA_COLLECTION_NAME,
        chroma_similarity_fn,
    )

    def _similarity(group: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        try:
            import chromadb

            client = chromadb.HttpClient(
                host=os.environ.get("MIKE_CHROMA_HOST", "chroma"),
                port=int(os.environ.get("MIKE_CHROMA_PORT", "8000")),
            )
            collection = client.get_or_create_collection(CHROMA_COLLECTION_NAME)
        except Exception:
            return []  # Chroma unreachable → detector reports nothing (§8.3)
        return chroma_similarity_fn(collection)(group)

    return _similarity


def _api_gateway_app() -> FastAPI:
    """Build the production gateway app with every seam wired (§1.2).

    The Telegram decision bridge (POST /internal/approvals/decide) verifies
    HMAC tokens minted with the shared internal key; without this minter the
    endpoint could only ever answer 401. The Phase 7 seams share the chat
    path's local model and the curator's duplicates detector gets the
    Chroma-backed similarity seam — both optional, both degrading honestly
    to their deterministic fallbacks when the backing service is missing.
    """
    from mike_common.security.service_tokens import ServiceTokenMinter
    from services.api_gateway.main import create_app

    llm_seam = _phase7_llm_seam()
    return create_app(
        db_session_factory=_build_session_factory(),
        jwt_manager=_build_jwt_manager(),
        service_minter=ServiceTokenMinter(
            secret=_secret("internal_service_hmac_key")
        ),
        # §4.3: n8n authenticates its allowlisted automation calls with
        # this token (Docker secret mike_automation_token).
        automation_token=_secret("mike_automation_token"),
        # Phase 7 agent seams (§8.1/§8.5/§8.6): one local model, three
        # surfaces; None keeps the deterministic fallbacks.
        triage_llm_fn=llm_seam,
        research_llm_fn=llm_seam,
        decision_llm_fn=llm_seam,
        # §8.3: Chroma-backed duplicates detector (lazy connect, per-call
        # degradation) — None only when Chroma is entirely unreachable.
        curation_similarity_fn=_curation_similarity_seam(),
    )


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
        app = _api_gateway_app()
    elif service == "knowledge_bank":
        from services.knowledge_bank.api import KBApiDeps

        deps = KBApiDeps.from_runtime(
            session_factory=_build_session_factory(),
            secret_reader=_secret,
        )
        app = factory(deps=deps)
    elif service == "document_generator":
        from services.document_generator.api import DocGenApiDeps

        docgen_deps = DocGenApiDeps.from_runtime(secret_reader=_secret)
        app = factory(deps=docgen_deps)
    else:  # debug_trace
        app = factory(db_session_factory=_build_session_factory())

    _add_startup_health(app, service)
    uvicorn.run(app, host=host, port=port, log_level="info")


def _run_worker(service: str, interval: int) -> int:
    """Run a worker in this (main) thread, exiting on SIGTERM/SIGINT."""
    from services.health_endpoint import HealthEndpoint

    health = HealthEndpoint(service)
    health.start()  # compose healthchecks probe /startup on workers too
    stop = asyncio.Event()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        return _run_worker_loop(service, interval, stop)
    finally:
        health.stop()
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


def _run_keepalive(service: str, interval: int) -> int:
    """Idle keepalive for stateless domain services: loop until stopped.

    These libraries are invoked through the API GW / n8n orchestration; their
    container exists for §1.2 placement and future function-call dispatch, so
    the process just proves liveness (healthcheck) and handles SIGTERM.
    """
    from services.health_endpoint import HealthEndpoint

    health = HealthEndpoint(service)
    health.start()  # compose healthchecks probe /startup on keepalives too
    stop = asyncio.Event()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        loop.run_until_complete(_keepalive_loop(service, interval, stop))
        return 0
    finally:
        health.stop()
        loop.close()
        asyncio.set_event_loop(None)


async def _keepalive_loop(service: str, interval: int, stop: asyncio.Event) -> int:
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
    return 0


def _refuse_pending(service: str, role: str) -> None:
    raise SystemExit(
        f"service '{service}' has no container entrypoint yet: the library "
        f"(services.{service}) is complete, but its {role} process wiring is "
        "pending — see TASK_BOARD P4-T07 (n8n orchestration callbacks). "
        f"Available {role} services: "
        f"{sorted(API_SERVICES if role == 'api' else WORKER_SERVICES)}"
    )


# ── CLI ────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mike", description="M.I.K.E. service runtime")
    sub = parser.add_subparsers(dest="role", required=True)

    api = sub.add_parser("api", help="Run a FastAPI service under uvicorn")
    api.add_argument("--service", required=True, choices=sorted(_ALL_SERVICES))
    api.add_argument(
        "--host",
        default="0.0.0.0",  # nosec B104 - container-only: §1.2 APIs bind every interface inside isolated bridge networks
    )
    api.add_argument("--port", type=int, default=8000)

    worker = sub.add_parser("worker", help="Run a long-running loop worker")
    worker.add_argument("--service", required=True, choices=sorted(_ALL_SERVICES))
    worker.add_argument(
        "--interval", type=int, default=30, help="Loop interval hint in seconds"
    )

    keepalive = sub.add_parser(
        "keepalive", help="Idle liveness loop for stateless domain services"
    )
    keepalive.add_argument("--service", required=True, choices=sorted(_ALL_SERVICES))
    keepalive.add_argument("--interval", type=int, default=60)

    args = parser.parse_args(argv)

    if args.role == "api":
        if args.service not in API_SERVICES:
            _refuse_pending(args.service, "api")
        _run_api(args.service, args.host, args.port)
        return 0

    if args.role == "keepalive":
        if args.service not in KEEPALIVE_SERVICES:
            _refuse_pending(args.service, "keepalive")
        return _run_keepalive(args.service, args.interval)

    if args.service not in WORKER_SERVICES:
        _refuse_pending(args.service, "worker")
    return _run_worker(args.service, args.interval)


if __name__ == "__main__":
    sys.exit(main())
