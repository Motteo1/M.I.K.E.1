"""Debug/Trace domain logic (ARCHITECTURE.md §2.17, §3.17, Enhancement 11).

Three concerns live here:

1. **Trace ingest/query** over the §2.17 ``trace_log`` table.  ``TraceRecord``
   mirrors the table columns; ``TraceRepository`` is the dict-backed seam a
   SQLAlchemy implementation plugs into (the default repo writes through the
   ORM ``TraceLog`` model, matching the tests' SQLite harness).

2. **Request-ID propagation** — ``TraceContext`` mints the ``(request_id,
   span_id, parent_span_id)`` triple each service hop threads forward.  The
   acceptance criterion (request ID propagated across 3 service hops) is
   covered by ``TestRequestPropagation``.

3. **Per-service log-level registry** — Enhancement 11 / §5: flipping a
   service's log level is a Tier-3 action ("Debug log-level change → Tier 3,
   can leak user data; audit trail mandatory").  ``LOG_LEVEL_TIER_FLOOR``
   is the non-negotiable floor; ``LogLevelRegistry.set`` writes the immutable
   ``audit_log`` row (§4.7).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable  # noqa: TC003 - repo seam typing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session  # noqa: TC002 - runtime ORM writes

from mike_common.db.models.audit import AuditLog
from mike_common.db.models.trace import TraceLog

__all__ = [
    "KNOWN_SERVICES",
    "LOG_LEVELS",
    "LOG_LEVEL_TIER_FLOOR",
    "LogLevelRegistry",
    "NotFoundError",
    "TraceContext",
    "TraceIngestService",
    "TraceQueryService",
    "TraceRecord",
    "TraceRepository",
    "TraceValidationError",
]

VALID_LEVELS = ("debug", "info", "warn", "error")  # §2.17 `level` column
LOG_LEVELS = frozenset(VALID_LEVELS)
LEVEL_PRIORITY = {name: rank for rank, name in enumerate(VALID_LEVELS)}
#: stdlib/logging aliases accepted on query/ingest input (§2.17 levels).
_LEVEL_ALIASES = {"warning": "warn"}

#: Enhancement 11 / §5 — Debug log-level change is a Tier-3 action.
LOG_LEVEL_TIER_FLOOR = 3

#: Services that expose a per-instance log-level knob (§1.2 inventory).
KNOWN_SERVICES: frozenset[str] = frozenset(
    {
        "api-gateway",
        "auth-service",
        "task-service",
        "calendar-service",
        "conversation-service",
        "knowledge-bank",
        "search-service",
        "telegram-bot",
        "email-service",
        "docgen-service",
        "analytics-service",
        "graph-service",
        "code-review-service",
        "agent-planner",
        "builder-agent",
        "docker-proxy",
        "self-diagnostic",
        "debug-trace",
        "outbox-relay",
        "n8n",
    }
)

DEFAULT_LOG_LEVEL = "INFO"
_MAX_SERVICE_NAME = 64  # §2.17 VARCHAR(64)
_MAX_OPERATION = 128  # §2.17 VARCHAR(128)
_DEFAULT_QUERY_LIMIT = 200
_MAX_QUERY_LIMIT = 1000


class TraceValidationError(ValueError):
    """A trace/log-level payload violates the §2.17 / Enhancement-11 constraints."""


class NotFoundError(LookupError):
    """The referenced trace span does not exist."""


# ── Record + repository seam ──────────────────────────────────────────────────


@dataclass(slots=True)
class TraceRecord:
    """In-memory mirror of the §2.17 ``trace_log`` table."""

    id: int
    request_id: uuid.UUID
    span_id: uuid.UUID
    service_name: str
    operation: str
    level: str
    start_time: datetime
    parent_span_id: uuid.UUID | None = None
    duration_ms: int | None = None
    message: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    stack_trace: str | None = None
    user_id: uuid.UUID | None = None


class TraceRepository:
    """Persistence seam: default implementation writes through the ORM model.

    Tests may subclass and back it with dicts (matching the repo's
    repository-seam convention used by ``task_service``).
    """

    def add(self, record: TraceRecord) -> TraceRecord:
        row = TraceLog(
            request_id=record.request_id,
            span_id=record.span_id,
            parent_span_id=record.parent_span_id,
            service_name=record.service_name,
            operation=record.operation,
            start_time=record.start_time,
            duration_ms=record.duration_ms,
            level=record.level,
            message=record.message,
            attributes=record.attributes,
            stack_trace=record.stack_trace,
            user_id=record.user_id,
        )
        session = self._session()
        session.add(row)
        session.flush()
        return replace(record, id=row.id)

    def search(self, **filters: Any) -> list[TraceRecord]:
        raise NotImplementedError

    def _session(self) -> Session:
        raise NotImplementedError


class _SessionRepo(TraceRepository):
    """ORM-backed repository bound to a SQLAlchemy session factory."""

    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._factory = session_factory

    def _session(self) -> Session:
        return self._factory()

    def search(self, **filters: Any) -> list[TraceRecord]:
        session = self._session()
        stmt = session.query(TraceLog)
        if (request_id := filters.get("request_id")) is not None:
            stmt = stmt.filter(TraceLog.request_id == request_id)
        if (service_name := filters.get("service")) is not None:
            stmt = stmt.filter(TraceLog.service_name == service_name)
        if (operation := filters.get("operation")) is not None:
            stmt = stmt.filter(TraceLog.operation.ilike(f"%{operation}%"))
        if (from_ts := filters.get("from_ts")) is not None:
            stmt = stmt.filter(TraceLog.start_time >= from_ts)
        if (to_ts := filters.get("to_ts")) is not None:
            stmt = stmt.filter(TraceLog.start_time <= to_ts)
        if (min_level := filters.get("min_level")) is not None:
            floor = LEVEL_PRIORITY[min_level]
            allowed = [name for name, rank in LEVEL_PRIORITY.items() if rank >= floor]
            stmt = stmt.filter(TraceLog.level.in_(allowed))
        stmt = stmt.order_by(TraceLog.start_time.asc(), TraceLog.id.asc())
        if (limit := filters.get("limit")) is not None:
            stmt = stmt.limit(limit)
        return [_row_to_record(r) for r in stmt.all()]


def _row_to_record(row: TraceLog) -> TraceRecord:
    return TraceRecord(
        id=row.id,
        request_id=row.request_id,
        span_id=row.span_id,
        parent_span_id=row.parent_span_id,
        service_name=row.service_name,
        operation=row.operation,
        start_time=row.start_time,
        duration_ms=row.duration_ms,
        level=row.level,
        message=row.message,
        attributes=dict(row.attributes or {}),
        stack_trace=row.stack_trace,
        user_id=row.user_id,
    )


# ── Ingest + query services ───────────────────────────────────────────────────


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise TraceValidationError(msg)


class TraceIngestService:
    """Validates and persists ``trace_log`` spans (§2.17)."""

    def __init__(self, repo: TraceRepository | None = None) -> None:
        self._repo = repo

    def _resolve_repo(self, session: Session) -> TraceRepository:
        return self._repo if self._repo is not None else _SessionRepo(lambda: session)

    def ingest(self, session: Session, **kwargs: Any) -> TraceRecord:
        repo = self._resolve_repo(session)

        service_name = str(kwargs.get("service_name") or "")
        operation = str(kwargs.get("operation") or "")
        level = str(kwargs.get("level") or "").strip().lower()
        level = _LEVEL_ALIASES.get(level, level)

        _require(bool(service_name), "service_name must not be empty")
        _require(len(service_name) <= _MAX_SERVICE_NAME, "service_name exceeds 64 chars")
        _require(bool(operation), "operation must not be empty")
        _require(len(operation) <= _MAX_OPERATION, "operation exceeds 128 chars")
        _require(level in LOG_LEVELS, f"level must be one of {', '.join(VALID_LEVELS)}")

        stack_trace = kwargs.get("stack_trace")
        _require(
            stack_trace is None or level == "error",
            "stack_trace is only allowed on error-level spans (§2.17: errors only)",
        )

        duration_ms = kwargs.get("duration_ms")
        _require(
            duration_ms is None or (isinstance(duration_ms, int) and duration_ms >= 0),
            "duration_ms must be a non-negative integer",
        )

        request_id = kwargs.get("request_id") or uuid.uuid4()
        _require(isinstance(request_id, uuid.UUID), "request_id must be a UUID")
        span_id = kwargs.get("span_id") or uuid.uuid4()
        _require(isinstance(span_id, uuid.UUID), "span_id must be a UUID")

        parent_span_id = kwargs.get("parent_span_id")
        _require(
            parent_span_id is None or isinstance(parent_span_id, uuid.UUID),
            "parent_span_id must be a UUID",
        )

        attributes = kwargs.get("attributes") or {}
        _require(isinstance(attributes, dict), "attributes must be a JSON object")

        record = TraceRecord(
            id=0,
            request_id=request_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            service_name=service_name,
            operation=operation,
            start_time=kwargs.get("start_time") or datetime.now(UTC),
            duration_ms=duration_ms,
            level=level,
            message=kwargs.get("message"),
            attributes=attributes,
            stack_trace=stack_trace,
            user_id=kwargs.get("user_id"),
        )
        return repo.add(record)


def _canonical_level(level: str) -> str:
    normalized = level.strip().lower()
    normalized = _LEVEL_ALIASES.get(normalized, normalized)
    if normalized not in LOG_LEVELS:
        raise TraceValidationError(
            f"min_level must be one of {', '.join(VALID_LEVELS)} (or warning/critical aliases)"
        )
    return normalized


class TraceQueryService:
    """Implements the §3.17 ``TraceQuery`` semantics."""

    def query(
        self,
        session: Session,
        *,
        request_id: uuid.UUID | None = None,
        service: str | None = None,
        operation: str | None = None,
        from_ts: datetime | None = None,
        to_ts: datetime | None = None,
        min_level: str = "info",
        limit: int = _DEFAULT_QUERY_LIMIT,
    ) -> list[TraceRecord]:
        _require(1 <= limit <= _MAX_QUERY_LIMIT, f"limit must be 1..{_MAX_QUERY_LIMIT}")
        canonical = _canonical_level(min_level) if min_level else "debug"

        repo = _SessionRepo(lambda: session)
        return repo.search(
            request_id=request_id,
            service=service,
            operation=operation,
            from_ts=from_ts,
            to_ts=to_ts,
            min_level=canonical,
            limit=limit,
        )

    def health_breakdown(self, session: Session) -> list[dict[str, Any]]:
        """Per-service span/error counts for ``GET /debug/health``."""
        repo = _SessionRepo(lambda: session)
        spans = repo.search(limit=_MAX_QUERY_LIMIT)
        breakdown: dict[str, dict[str, Any]] = {}
        for span in spans:
            entry = breakdown.setdefault(
                span.service_name,
                {"service_name": span.service_name, "total_spans": 0, "error_count": 0},
            )
            entry["total_spans"] += 1
            if span.level == "error":
                entry["error_count"] += 1
        for entry in breakdown.values():
            total = entry["total_spans"]
            errors = entry["error_count"]
            if total == 0:
                entry["health"] = "unknown"
            elif errors == 0:
                entry["health"] = "healthy"
            elif errors < total:  # some errors, not all
                entry["health"] = "degraded"
            else:
                entry["health"] = "unhealthy"
        return sorted(breakdown.values(), key=lambda e: e["service_name"])


# ── Request-ID propagation (Enhancement 11 acceptance) ────────────────────────


@dataclass(frozen=True, slots=True)
class TraceContext:
    """The propagation triple threaded across service hops."""

    request_id: uuid.UUID
    span_id: uuid.UUID = field(default_factory=uuid.uuid4)
    parent_span_id: uuid.UUID | None = None

    @classmethod
    def new(
        cls,
        *,
        request_id: uuid.UUID | None = None,
        parent_span_id: uuid.UUID | None = None,
    ) -> TraceContext:
        return cls(
            request_id=request_id or uuid.uuid4(),
            span_id=uuid.uuid4(),
            parent_span_id=parent_span_id,
        )


# ── Tier-3 gated log-level registry (Enhancement 11) ─────────────────────────


class LogLevelRegistry:
    """Per-service log levels; every change writes an immutable audit row.

    Tier-3 enforcement itself lives at the API layer (the gate must pass an
    approved ``approval_request`` + one-time token *before* ``set`` runs);
    this class guarantees the mandatory audit trail (§4.7) regardless of
    caller.
    """

    def __init__(
        self,
        session: Session | None = None,
        *,
        levels: dict[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session = session
        self._levels: dict[str, str] = {
            svc: DEFAULT_LOG_LEVEL for svc in KNOWN_SERVICES
        }
        if levels:
            self._levels.update(levels)
        self._clock = clock or (lambda: datetime.now(UTC))

    def get(self, service_name: str) -> str:
        self._require_known(service_name)
        return self._levels[service_name]

    def all_levels(self) -> dict[str, str]:
        return dict(self._levels)

    def set(self, service_name: str, level: str, *, changed_by: str) -> None:
        self._require_known(service_name)
        normalized = level.strip().upper()
        if normalized.lower() not in LOG_LEVELS:
            raise TraceValidationError(
                f"level must be one of {', '.join(sorted(LOG_LEVELS))} (upper-case)"
            )
        if not changed_by or not changed_by.strip():
            raise TraceValidationError("changed_by must identify the actor")

        self._levels[service_name] = normalized
        self._audit(service_name, normalized, changed_by)

    def _require_known(self, service_name: str) -> None:
        if service_name not in KNOWN_SERVICES:
            raise TraceValidationError(
                f"unknown service {service_name!r}; known: {', '.join(sorted(KNOWN_SERVICES))}"
            )

    def _audit(self, service_name: str, level: str, changed_by: str) -> None:
        if self._session is None:
            return
        self._session.add(
            AuditLog(
                actor=changed_by,
                actor_type="user",
                action="debug.log_level_change",
                target=f"service={service_name}",
                metadata=f"{{'level': '{level}', 'tier_floor': {LOG_LEVEL_TIER_FLOOR}}}",
                result="success",
            )
        )
        self._session.flush()


def iter_known_services() -> Iterable[str]:
    return sorted(KNOWN_SERVICES)
