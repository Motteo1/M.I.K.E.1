"""structlog JSON logging configuration (Enhancement 11).

Every service renders structured logs as single-line JSON with the common
fields: ``timestamp``, ``level``, ``service``, ``event`` plus arbitrary
bound key/values (``request_id``, ``operation``, ...).  ``render_json`` is
the pure formatting core used by tests and by the structlog processor.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

import structlog

__all__ = [
    "configure_logging",
    "get_logger",
    "level_priority",
    "render_json",
    "should_log",
]

_LEVEL_ALIASES = {"warning": "warn", "critical": "error", "fatal": "error"}
_PRIORITY = {"debug": 10, "info": 20, "warn": 30, "error": 40}


def _canonical(level: str) -> str:
    normalized = level.strip().lower()
    return _LEVEL_ALIASES.get(normalized, normalized)


def level_priority(level: str) -> int:
    return _PRIORITY[_canonical(level)]


def should_log(level: str, *, threshold: str) -> bool:
    """True when *level* passes the *threshold* (aliases accepted)."""
    return level_priority(level) >= level_priority(threshold)


def render_json(level: str, event: str, /, **fields: Any) -> str:
    """Render one structured-log line: the single source of JSON truth."""
    payload: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "level": _canonical(level),
        "event": event,
    }
    if (service := fields.pop("service", None)) is not None:
        payload["service"] = service
    payload.update(fields)
    return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(*, service_name: str, level: str = "INFO") -> None:
    """Configure structlog for a service: JSON renderer + stdlib bridge."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _service_prefix(service_name),
            structlog.processors.JSONRenderer(serializer=lambda obj, **_: json.dumps(obj, default=str)),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level_priority(level)),
        cache_logger_on_first_use=True,
    )


def _service_prefix(service_name: str) -> structlog.types.Processor:
    def processor(_logger: Any, _method: str, event_dict: structlog.types.EventDict) -> structlog.types.EventDict:
        event_dict.setdefault("service", service_name)
        return event_dict

    return processor


def get_logger(**initial: Any) -> structlog.stdlib.BoundLogger:
    """Return a bound logger; use ``.bind(request_id=...)`` per request."""
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(**initial)
    return logger


def bridge_stdlib_level(stdlib_name: str) -> int:
    """Map a stdlib logging name onto our priority (used by the OTel bridge)."""
    stdlib = logging.getLevelName(stdlib_name.upper())
    mapping = {logging.DEBUG: "debug", logging.INFO: "info", logging.WARNING: "warn", logging.ERROR: "error", logging.CRITICAL: "error"}
    return _PRIORITY.get(mapping.get(stdlib, "info"), _PRIORITY["info"])
