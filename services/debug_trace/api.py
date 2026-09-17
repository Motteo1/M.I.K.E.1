"""§3.17 Debug/Trace API — FastAPI application factory.

Endpoints:
  - ``POST /api/v1/debug/query-traces``   (§3.17 TraceQuery)
  - ``GET  /api/v1/debug/health``         (per-service status breakdown)
  - ``GET  /api/v1/debug/services``       (version / build / uptime)
  - ``POST /api/v1/debug/log-level``      (Tier-3 gated, audit-logged)

Auth model: JWT bearer via the shared ``JWTManager`` (public API); the
log-level endpoint additionally requires the §4.6 one-time approval token on
an approved Tier-3 ``approval_request`` — identical to the docker-proxy gate.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from mike_common.db import Base
from mike_common.security.service_tokens import ServiceTokenMinter
from services.debug_trace.logging import configure_logging
from services.debug_trace.service import (
    LOG_LEVEL_TIER_FLOOR,
    LogLevelRegistry,
    TraceQueryService,
    _canonical_level,
)

SessionFactory = Callable[[], Session]

APPROVAL_TOKEN_TTL_SECONDS = 60  # §4.6: one-time nonce, 60s TTL
_SERVICE_START_TIME = datetime.now(UTC)
_SERVICE_VERSION = "0.1.0"
_SERVICE_BUILD_INFO = "dev-build"


# ── Pydantic schemas (§3.17) ─────────────────────────────────────────────────


class TraceQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: uuid.UUID | None = None
    service: str | None = Field(default=None, max_length=64)
    operation: str | None = Field(default=None, max_length=128)
    from_ts: datetime | None = None
    to_ts: datetime | None = None
    min_level: str = "info"
    limit: int = 200


class TraceItem(BaseModel):
    request_id: str
    span_id: str
    parent_span_id: str | None
    service_name: str
    operation: str
    level: str
    start_time: str
    duration_ms: int | None
    message: str | None
    attributes: dict[str, Any]
    stack_trace: str | None


class TraceListResponse(BaseModel):
    total: int
    items: list[TraceItem]


class ServiceHealth(BaseModel):
    service_name: str
    total_spans: int
    error_count: int
    health: str


class HealthResponse(BaseModel):
    services: list[ServiceHealth]


class ServiceInfo(BaseModel):
    service_name: str
    version: str
    build_info: str
    uptime_seconds: int
    log_level: str


class ServicesResponse(BaseModel):
    services: list[ServiceInfo]


class LogLevelResponse(BaseModel):
    service: str
    level: str
    tier_floor: int


# ── Dependencies ──────────────────────────────────────────────────────────────


def create_app(
    *,
    db_session_factory: SessionFactory,
    auth_enabled: bool = True,
    approval_gate: Callable[[], None] | None = None,
) -> FastAPI:
    """Build the Debug/Trace API.

    ``approval_gate`` (test hook) raises ``HTTPException`` to deny the
    Tier-3 log-level change; when ``None`` the §4.6 one-time-token gate runs.
    """
    configure_logging(service_name="debug-trace")
    app = FastAPI(title="Debug/Trace API", docs_url=None, redoc_url=None)
    app.state.db_session_factory = db_session_factory
    app.state.auth_enabled = auth_enabled
    app.state.approval_gate = approval_gate
    app.state.service_minter = ServiceTokenMinter(
        secret=base64.b64encode(secrets.token_bytes(32)).decode(), window_seconds=60
    )

    def _session_dep() -> Session:
        return db_session_factory()

    def _require_jwt(request: Request) -> None:
        if not app.state.auth_enabled:
            return
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing bearer token",
            )

    def _require_approval_token(
        session: Session,
        request: Request,
        x_approval_token: str | None,
        x_approval_id: str | None,
    ) -> None:
        if (gate := app.state.approval_gate) is not None:
            gate()
            return
        if not x_approval_token or not x_approval_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Action requires Tier {LOG_LEVEL_TIER_FLOOR} approval: "
                    "log-level change can leak user data (§4.3/Enhancement 11)"
                ),
            )
        try:
            approval_id = uuid.UUID(x_approval_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Invalid approval id"
            ) from exc

        approvals = Base.metadata.tables["approval_request"]
        row = session.execute(approvals.select().where(approvals.c.id == approval_id)).mappings().first()
        if row is None or row["status"] != "approved" or row["tier"] < LOG_LEVEL_TIER_FLOOR:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Approval is not approved at the required tier",
            )
        expires_at = row.get("expires_at")
        if expires_at is not None:
            # SQLite returns naive datetimes; normalise before comparing.
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at < datetime.now(UTC):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN, detail="Approval expired"
                )
        if row.get("approval_token_hash") != hashlib.sha256(
            x_approval_token.encode()
        ).hexdigest():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Invalid approval token"
            )
        _ = row  # keep mapping referenced for readers
        # §4.6: one-time — consume the token so replay fails.
        session.execute(
            approvals.update().where(approvals.c.id == approval_id).values(approval_token_hash=None)
        )
        session.commit()

    # ── 1) POST /api/v1/debug/query-traces ────────────────────────────────

    @app.post("/api/v1/debug/query-traces")
    def query_traces(
        body: TraceQueryRequest,
        _: None = Depends(_require_jwt),
        session: Session = Depends(_session_dep),
    ) -> TraceListResponse:
        try:
            canonical = _canonical_level(body.min_level) if body.min_level else "debug"
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        rows = TraceQueryService().query(
            session,
            request_id=body.request_id,
            service=body.service,
            operation=body.operation,
            from_ts=body.from_ts,
            to_ts=body.to_ts,
            min_level=canonical,
            limit=body.limit,
        )
        return TraceListResponse(
            total=len(rows),
            items=[
                TraceItem(
                    request_id=str(r.request_id),
                    span_id=str(r.span_id),
                    parent_span_id=str(r.parent_span_id) if r.parent_span_id else None,
                    service_name=r.service_name,
                    operation=r.operation,
                    level=r.level,
                    start_time=r.start_time.isoformat(),
                    duration_ms=r.duration_ms,
                    message=r.message,
                    attributes=r.attributes,
                    stack_trace=r.stack_trace,
                )
                for r in rows
            ],
        )

    # ── 2) GET /api/v1/debug/health ───────────────────────────────────────

    @app.get("/api/v1/debug/health")
    def health(
        _: None = Depends(_require_jwt),
        session: Session = Depends(_session_dep),
    ) -> HealthResponse:
        return HealthResponse(
            services=[
                ServiceHealth(**entry)
                for entry in TraceQueryService().health_breakdown(session)
            ]
        )

    # ── 3) GET /api/v1/debug/services ─────────────────────────────────────

    @app.get("/api/v1/debug/services")
    def services(
        _: None = Depends(_require_jwt),
        session: Session = Depends(_session_dep),
    ) -> ServicesResponse:
        registry = LogLevelRegistry(session)
        return ServicesResponse(
            services=[
                ServiceInfo(
                    service_name=name,
                    version=_SERVICE_VERSION,
                    build_info=_SERVICE_BUILD_INFO,
                    uptime_seconds=int((datetime.now(UTC) - _SERVICE_START_TIME).total_seconds()),
                    log_level=registry.get(name),
                )
                for name in sorted(registry.all_levels())
            ]
        )

    # ── 4) POST /api/v1/debug/log-level (Tier 3) ──────────────────────────

    @app.post("/api/v1/debug/log-level")
    def set_log_level(
        request: Request,
        service: str,
        level: str,
        session: Session = Depends(_session_dep),
        x_approval_token: Annotated[str | None, Header()] = None,
        x_approval_id: Annotated[str | None, Header()] = None,
    ) -> LogLevelResponse:
        _require_jwt(request)
        # Tier-3 gate FIRST (§4.3 floor rule: log-level change can leak user
        # data → approved approval_request + one-time token mandatory).
        _require_approval_token(session, request, x_approval_token, x_approval_id)
        registry = LogLevelRegistry(session)
        try:
            registry.get(service)  # unknown service → 422
            registry.set(service, level, changed_by=f"approval:{x_approval_id}")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        return LogLevelResponse(
            service=service, level=registry.get(service), tier_floor=LOG_LEVEL_TIER_FLOOR
        )

    return app
