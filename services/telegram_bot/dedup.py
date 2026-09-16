"""Dedup cache (§4.2: Telegram decisions dedup against UI approvals).

Keys expire after a TTL so long-lived pending approvals can be re-notified,
but a decision recorded moments ago is never delivered twice.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass, field
from typing import Any


def decision_key(request_id: str, channel: str) -> str:
    """Stable dedup key for an approval decision on a channel."""
    return f"decision:{channel}:{request_id}"


@dataclass
class DedupCache:
    ttl_seconds: float = 300.0
    _store: dict[str, float] = field(default_factory=dict)
    _now_fn: Any = _time.monotonic

    def seen(self, key: str) -> bool:
        """Record ``key``; returns True if it was already seen (live)."""
        now = self._now_fn()
        self._evict(now)
        if key in self._store:
            return True
        self._store[key] = now
        return False

    def advance_clock(self, seconds: float) -> None:
        """Test helper: shift the monotonic clock forward."""
        original = self._now_fn
        shifted = original() + seconds
        self._now_fn = lambda: shifted

    def _evict(self, now: float) -> None:
        cutoff = now - self.ttl_seconds
        self._store = {k: t for k, t in self._store.items() if t > cutoff}


__all__ = ["DedupCache", "decision_key"]
