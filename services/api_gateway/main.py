"""API Gateway — FastAPI application factory.

Usage:
    from api_gateway.main import create_app
    app = create_app(db_session_factory=..., jwt_manager=...)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI

from .dependencies import set_automation_token, set_dependencies
from .llm import ChatLLM, build_chat_llm_from_env
from .routers.approvals import batch_router as batches_router
from .routers.approvals import router as approvals_router
from .routers.auth import router as auth_router
from .routers.builder import router as builder_router
from .routers.calendar import router as calendar_router
from .routers.chat import router as chat_router
from .routers.code_review import router as code_review_router
from .routers.conversations import router as conversations_router
from .routers.decisions import decisions_router
from .routers.diagnostics import router as diagnostics_router
from .routers.health import router as health_router
from .routers.interests import router as interests_router
from .routers.internal import configure_internal
from .routers.internal import router as internal_router
from .routers.knowledge_curator import curation_router
from .routers.meetings import meetings_router
from .routers.news import router as news_router
from .routers.notifications import notifications_router
from .routers.planner import router as planner_router
from .routers.recommender import recommendations_router
from .routers.red_team import red_team_router
from .routers.reflection import reflection_router
from .routers.research import research_router
from .routers.schedule import schedule_router
from .routers.tasks import reminders_router, tasks_router
from .routers.telegram import router as telegram_router
from .routers.telegram import ui_router as telegram_ui_router
from .routers.triage import triage_router
from .routers.weekly_review import weekly_review_router

if TYPE_CHECKING:
    from collections.abc import Callable

    from mike_common.security.jwt_manager import JWTManager


def create_app(
    db_session_factory: Any = None,
    jwt_manager: JWTManager | None = None,
    service_minter: Any = None,
    automation_token: str | None = None,
    tool_llm_fn: Callable[[str], str] | None = None,
    triage_llm_fn: Callable[[str], str] | None = None,
    research_search_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    research_llm_fn: Callable[[str], str] | None = None,
    decision_llm_fn: Callable[[str], str] | None = None,
    curation_similarity_fn: Callable[[list[dict[str, Any]]], list[tuple[str, str, float]]] | None = None,
    code_review_findings_fn: Callable[..., Any] | None = None,
    diagnostic_scan_fn: Callable[..., Any] | None = None,
    chat_llm: ChatLLM | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="M.I.K.E. API Gateway",
        description="Self-hosted, offline-capable personal AI assistant",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # Chat model: injected (tests) or built from MIKE_OLLAMA_URL (production,
    # in-network Ollama); None means 'no model configured' and chat degrades
    # honestly instead of failing.
    app.state.chat_llm = chat_llm if chat_llm is not None else build_chat_llm_from_env()

    # Store dependencies on app.state for router access
    if db_session_factory is not None:
        app.state.db_session_factory = db_session_factory
    if jwt_manager is not None:
        app.state.jwt_manager = jwt_manager
        set_dependencies(jwt_manager, db_session_factory)
    # §4.3 automation channel: n8n presents X-Mike-Automation on the allowlisted
    # routes (see dependencies.AUTOMATION_ALLOWLIST); without a token the
    # channel stays disabled and only human JWTs authenticate.
    set_automation_token(automation_token)
    # P6-T07: optional injected model for tool recommendations; without it
    # the gateway answers with the offline heuristic engine.
    if tool_llm_fn is not None:
        app.state.tool_llm_fn = tool_llm_fn
    # P7-T01 (§8.1): optional injected model for inbox triage; without it
    # the deterministic fallback classifier answers (offline-first).
    if triage_llm_fn is not None:
        app.state.triage_llm_fn = triage_llm_fn

    # P7-T05 (§8.5): optional search/model seams for the research agent. With
    # no search seam the agent runs its explicit offline KB-only synthesis.
    if research_search_fn is not None:
        app.state.research_search_fn = research_search_fn
    if research_llm_fn is not None:
        app.state.research_llm_fn = research_llm_fn

    # P7-T06 (§8.6): optional model for the labelled "fresh perspective" only;
    # without it the memo stays a pure local-evidence synthesis.
    if decision_llm_fn is not None:
        app.state.decision_llm_fn = decision_llm_fn

    # P7-T03 (§8.3): optional similarity seam for the curator's duplicates
    # detector; without it duplicates report nothing and the other detectors
    # keep working (offline contract).
    if curation_similarity_fn is not None:
        app.state.curation_similarity_fn = curation_similarity_fn

    # §3.13: optional findings seam for the code reviewer. Without it the
    # gateway runs the deterministic offline structural reviewer.
    if code_review_findings_fn is not None:
        app.state.code_review_findings_fn = code_review_findings_fn
    # §3.16: optional scanner seam. Without it the diagnostic run uses the
    # subprocess harness (pylint/bandit) and reports a failed run if absent.
    if diagnostic_scan_fn is not None:
        app.state.diagnostic_scan_fn = diagnostic_scan_fn

    # Mount routers
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(approvals_router)
    app.include_router(batches_router)
    app.include_router(chat_router)
    app.include_router(planner_router)
    app.include_router(builder_router)
    app.include_router(code_review_router)
    app.include_router(diagnostics_router)
    app.include_router(news_router)
    app.include_router(interests_router)
    app.include_router(calendar_router)
    app.include_router(conversations_router)
    app.include_router(tasks_router)
    app.include_router(notifications_router)
    app.include_router(reminders_router)
    app.include_router(schedule_router)
    app.include_router(recommendations_router)
    app.include_router(triage_router)
    app.include_router(meetings_router)
    app.include_router(curation_router)
    app.include_router(reflection_router)
    app.include_router(research_router)
    app.include_router(decisions_router)
    app.include_router(red_team_router)
    app.include_router(weekly_review_router)
    app.include_router(internal_router)
    app.include_router(telegram_router)
    app.include_router(telegram_ui_router)

    # P6-T01: the internal decide bridge shares the gateway's DB factory and
    # verifies HMAC service tokens minted for sender=telegram-bot /
    # audience=api-gateway. Without a minter every internal call is refused,
    # so the runtime must inject one (see services/runtime.py).
    configure_internal(minter=service_minter, session_factory=db_session_factory)

    return app
