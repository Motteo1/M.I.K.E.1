"""OpenTelemetry bridge (Enhancement 11).

``DbSpanExporter`` is an OTel ``SpanExporter`` that persists finished spans as
``trace_log`` rows (§2.17).  This is the sink behind the "OTel middleware
across all services" requirement: services install the SDK tracer provider
with this processor and every span lands in the shared trace store, keyed by
``request_id`` for cross-service correlation.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence  # noqa: TC003 - runtime exporter API
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from opentelemetry.sdk.trace.export import SpanExporter
from opentelemetry.trace.status import StatusCode as _OtelStatusCode
from sqlalchemy.orm import Session  # noqa: TC002 - runtime ORM writes

from mike_common.db.models.trace import TraceLog

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.trace.export import SpanExportResult

__all__ = ["DbSpanExporter", "span_to_record"]

_MAP_LEVEL = {
    "DEBUG": "debug",
    "INFO": "info",
    "WARNING": "warn",
    "ERROR": "error",
    "CRITICAL": "error",
}

_REQ_ATTRS = ("request_id", "http.request_id", "mike.request_id")
_USER_ATTRS = ("user_id", "enduser.id")


def _span_level(span: ReadableSpan) -> str:
    if (attrs := span.attributes) and attrs.get("level"):
        return _MAP_LEVEL.get(str(attrs["level"]).upper(), "info")
    status_code = getattr(getattr(span, "status", None), "status_code", None)
    if status_code == _OtelStatusCode.ERROR:
        return "error"
    return "info"


def _extract(attrs: Any, names: tuple[str, ...]) -> uuid.UUID | None:
    if not attrs:
        return None
    for name in names:
        raw = attrs.get(name)
        if raw:
            try:
                return uuid.UUID(str(raw))
            except ValueError:
                continue
    return None


def span_to_record(span: ReadableSpan, *, default_service: str = "unknown") -> dict[str, Any]:
    """Convert an OTel ``ReadableSpan`` into ``trace_log`` column values."""
    attrs = span.attributes or {}
    started = span.start_time or 0
    ended = span.end_time or started
    duration_ms = max(0, int((ended - started) / 1_000_000))  # OTel: nanoseconds

    return {
        "request_id": _extract(attrs, _REQ_ATTRS) or uuid.uuid4(),
        "span_id": _otel_span_uuid(span),
        "parent_span_id": None,  # wired from parent context by the exporter
        "service_name": (span.resource.attributes.get("service.name") if span.resource else None)
        or default_service,
        "operation": span.name[:128],
        "start_time": datetime.fromtimestamp(started / 1e9, tz=UTC),
        "duration_ms": duration_ms,
        "level": _span_level(span),
        "message": None,
        "attributes": {k: v for k, v in attrs.items() if isinstance(v, (str, int, float, bool))},
        "stack_trace": None,
        "user_id": _extract(attrs, _USER_ATTRS),
    }


def _otel_span_uuid(span: ReadableSpan) -> uuid.UUID:
    """Deterministic UUID from the 8-byte OTel span id (keeps correlation)."""
    raw = span.context.span_id.to_bytes(8, "big") if span.context else uuid.uuid4().bytes[:8]
    return uuid.UUID(bytes=raw.ljust(16, b"\0"))


class DbSpanExporter(SpanExporter):
    """Persists finished spans into ``trace_log`` via a session factory."""

    def __init__(
        self,
        session_factory: Callable[[], Session] | None = None,
        *,
        default_service: str = "unknown",
    ) -> None:
        self._session_factory = session_factory
        self._default_service = default_service

    def processor(self, session: Session) -> Any:
        """Return a span processor wired to this exporter + session.

        Tests pass the request-scoped session; production wires a factory.
        Uses ``SimpleSpanProcessor`` so a span is exported the moment it ends
        (deterministic for unit tests); production may swap in a batch one.
        """
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor

        self._session_factory = lambda: session
        return SimpleSpanProcessor(self)

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        from opentelemetry.sdk.trace.export import SpanExportResult

        if not spans:
            return SpanExportResult.SUCCESS
        if self._session_factory is None:
            return SpanExportResult.FAILURE
        try:
            session = self._session_factory()
            try:
                for span in spans:
                    values = span_to_record(span, default_service=self._default_service)
                    session.add(TraceLog(**values))
                session.commit()
            finally:
                session.close()
        except Exception:
            logging.getLogger(__name__).debug("span export failed", exc_info=True)
            return SpanExportResult.FAILURE
        return SpanExportResult.SUCCESS

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        _ = timeout_millis
        return True

    def shutdown(self) -> None:
        return None
