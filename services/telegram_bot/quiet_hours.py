"""Quiet hours (user table §2.1: quiet_hours_start/end TIME columns).

Overnight windows (e.g. 23:00 → 07:00) wrap midnight; start is
inclusive, end exclusive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time

_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})$")


def parse_hhmm(value: str) -> time:
    """Parse a strict ``HH:MM`` (24h) string; raises ValueError otherwise."""
    match = _HHMM_RE.match(value)
    if match is None:
        raise ValueError(f"invalid HH:MM time: {value!r}")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ValueError(f"time out of range: {value!r}")
    return time(hour, minute)


@dataclass
class QuietHoursWindow:
    """A possibly-overnight quiet window; ``active=False`` disables it."""

    start: time
    end: time
    active: bool = True

    def contains(self, moment: time) -> bool:
        if not self.active:
            return False
        if self.start <= self.end:
            return self.start <= moment < self.end
        return moment >= self.start or moment < self.end


def is_quiet_time(window: QuietHoursWindow | None, now: datetime) -> bool:
    if window is None:
        return False
    return window.contains(now.time())


__all__ = ["QuietHoursWindow", "is_quiet_time", "parse_hhmm"]
