"""Login brute-force throttle (P6-T05).

A pure, in-process ``LoginThrottle``: repeated failed logins inside a sliding
window lock the username for a bounded period; a successful login clears the
count. Lockouts are strictly per-username — an attacker spraying one name
cannot lock another account.

Per-process by design: the gateway deploys as a single container, so
in-memory state is exact. If the gateway is ever scaled out, back this with
the shared database (the audit machinery for lockout events already exists).
"""

from __future__ import annotations

import os
from collections import defaultdict, deque
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

DEFAULT_MAX_FAILURES = 5
DEFAULT_LOCKOUT_MINUTES = 15
DEFAULT_WINDOW_MINUTES = 15


def _default_max_failures() -> int:
    return int(os.environ.get("MIKE_LOGIN_MAX_FAILURES", str(DEFAULT_MAX_FAILURES)))


def _default_lockout_minutes() -> int:
    return int(os.environ.get("MIKE_LOGIN_LOCKOUT_MINUTES", str(DEFAULT_LOCKOUT_MINUTES)))


class LoginThrottle:
    """Sliding-window failure counter with a per-username lockout."""

    def __init__(
        self,
        *,
        max_failures: int | None = None,
        lockout_minutes: int | None = None,
        window_minutes: int = DEFAULT_WINDOW_MINUTES,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._max_failures = max_failures if max_failures is not None else _default_max_failures()
        self._lockout = timedelta(minutes=lockout_minutes or DEFAULT_LOCKOUT_MINUTES)
        self._window = timedelta(minutes=window_minutes)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._failures: dict[str, deque[datetime]] = defaultdict(deque)
        self._locked_until: dict[str, datetime] = {}

    def _now(self) -> datetime:
        now = self._clock()
        return now if now.tzinfo else now.replace(tzinfo=UTC)

    def record_failure(self, username: str, *, now: datetime | None = None) -> None:
        """Count a failed login; reaching the threshold locks the username.

        Returns nothing — lock state is observed via :meth:`is_locked`, which
        callers compare before/after to detect a fresh lockout transition.
        """
        moment = (now if now is not None else self._now())
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        queue = self._failures[username]
        cutoff = moment - self._window
        while queue and queue[0] < cutoff:
            queue.popleft()
        queue.append(moment)
        if len(queue) >= self._max_failures:
            self._locked_until[username] = moment + self._lockout

    def record_success(self, username: str) -> None:
        """A successful login clears the failure count and any lockout."""
        self._failures.pop(username, None)
        self._locked_until.pop(username, None)

    def is_locked(self, username: str, *, now: datetime | None = None) -> tuple[bool, datetime | None]:
        """Whether the username is currently locked (and until when)."""
        moment = (now if now is not None else self._now())
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        until = self._locked_until.get(username)
        if until is not None and moment < until:
            return True, until
        if until is not None:
            # Lockout expired: drop it together with the failures that caused
            # it, so the sliding-window counter below cannot resurrect it.
            self._locked_until.pop(username, None)
            self._failures.pop(username, None)
        # Also enforce the pure counter (covers direct record_failure callers).
        queue = self._failures.get(username, deque())
        cutoff = moment - self._window
        recent = sum(1 for ts in queue if ts >= cutoff)
        if recent >= self._max_failures:
            last = max(ts for ts in queue if ts >= cutoff)
            return True, last + self._lockout
        return False, None


__all__ = ["LoginThrottle"]
