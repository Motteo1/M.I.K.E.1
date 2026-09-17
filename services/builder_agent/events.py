"""Build progress event stream (enhancement #6).

Every stage of the build pipeline emits a ``BuildEvent`` with a timestamp,
stage name, status, and detail message.  The ``EventStream`` accumulates
events in order and provides a ``timeline`` property for the UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

__all__ = ["VALID_STAGES", "BuildEvent", "EventStream"]

VALID_STAGES: Final[frozenset[str]] = frozenset({
    "analyze",
    "generate",
    "test",
    "lint",
    "fix",
    "security",
    "stage",
    "deploy",
    "rollback",
    "done",
    "failed",
})


class BuildEventError(ValueError):
    """Invalid stage name."""


@dataclass(frozen=True, slots=True)
class BuildEvent:
    stage: str
    status: str  # started / completed / failed
    detail: str
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.stage not in VALID_STAGES:
            raise BuildEventError(f"stage must be one of {sorted(VALID_STAGES)}")


class EventStream:
    """Accumulates build events in order."""

    def __init__(self) -> None:
        self._events: list[BuildEvent] = []

    @property
    def timeline(self) -> list[BuildEvent]:
        return list(self._events)

    @property
    def last(self) -> BuildEvent | None:
        return self._events[-1] if self._events else None

    def emit(self, stage: str, status: str, detail: str) -> BuildEvent:
        event = BuildEvent(stage=stage, status=status, detail=detail)
        self._events.append(event)
        return event

    def has_failures(self) -> bool:
        return any(e.status == "failed" for e in self._events)
