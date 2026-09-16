"""Connectivity-aware outbox queue.

Messages are always buffered on ``enqueue`` (the §2.6 outbox pattern:
write first, deliver later).  Delivery happens exclusively via ``flush``
while connected.  Strict ordering is preserved via head-of-line
blocking: ``flush`` stops at the first failed delivery, keeping that
message (and everything behind it) in order.  After ``max_attempts``
failures a message moves to dead letters.  (§2.6 outbox_message
semantics: pending → sending → sent/failed.)
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Protocol


class Transport(Protocol):
    """Anything that can deliver a payload string and report success."""

    def deliver(self, payload: str) -> bool: ...


@dataclass
class OutboxMessage:
    message_id: str
    payload: str
    attempts: int = 0
    max_attempts: int | None = None  # falls back to queue default


DEFAULT_MAX_ATTEMPTS = 5


class OutboxQueue:
    """FIFO outbox with connectivity awareness and bounded retries."""

    def __init__(
        self,
        *,
        transport: Transport,
        connected: bool,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        self._transport = transport
        self._connected = connected
        self._default_max_attempts = max_attempts
        self._pending: deque[OutboxMessage] = deque()
        self._dead_letters: list[OutboxMessage] = []

    # ── state ────────────────────────────────────────────────────────────

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def dead_letter_count(self) -> int:
        return len(self._dead_letters)

    def peek_order(self) -> list[OutboxMessage]:
        return list(self._pending)

    # ── operations ───────────────────────────────────────────────────────

    def enqueue(self, message: OutboxMessage) -> None:
        """Buffer a message.  Delivery happens on the next ``flush``."""
        self._pending.append(message)

    def set_connected(self, connected: bool) -> None:
        """Toggle connectivity.  Callers flush after reconnecting."""
        self._connected = connected

    def flush(self) -> int:
        """Deliver pending messages in order while connected.

        No-op while offline.  Head-of-line blocking: stops at the first
        failed delivery so FIFO order is never violated.  Returns the
        number of messages delivered in this pass.
        """
        if not self._connected:
            return 0

        delivered = 0
        while self._pending:
            message = self._pending[0]
            message.attempts += 1
            if self._transport.deliver(message.payload):
                self._pending.popleft()
                delivered += 1
                continue
            # Failed: stop here to preserve ordering.
            limit = message.max_attempts or self._default_max_attempts
            if message.attempts >= limit:
                self._pending.popleft()
                self._dead_letters.append(message)
                continue  # skip the poisoned head, keep ordering behind it
            break
        return delivered
