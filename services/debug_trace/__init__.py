"""Debug/Trace Service (P2-T19, ARCHITECTURE.md §2.17, §3.17, Enhancement 11).

Modules:
  - ``service``   — trace ingest/query over ``trace_log``, request-ID
                    propagation context, and the Tier-3 gated log-level
                    registry (audit-logged, §4.7).
  - ``logging``   — structlog JSON configuration + render helpers.
  - ``otel``      — OpenTelemetry SDK exporter that persists finished spans
                    as ``trace_log`` rows (the OTel middleware sink).
  - ``api``       — FastAPI app factory implementing the §3.17 endpoints.
"""

from services.debug_trace.service import (
    LOG_LEVEL_TIER_FLOOR,
    LogLevelRegistry,
    TraceContext,
    TraceIngestService,
    TraceQueryService,
)

__all__ = [
    "LOG_LEVEL_TIER_FLOOR",
    "LogLevelRegistry",
    "TraceContext",
    "TraceIngestService",
    "TraceQueryService",
]
