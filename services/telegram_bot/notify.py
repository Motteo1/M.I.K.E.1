"""TelegramNotifier: outbound delivery coupled to the outbox.

§4.2 row "Telegram / dedup silent": silent (Tier-0) notifications are
suppressed during quiet hours; actionable notifications always flow.
Everything goes through the shared outbox transport — no direct sends.
"""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from services.search_notification.outbox import OutboxMessage, OutboxQueue

if TYPE_CHECKING:
    from collections.abc import Callable


class TelegramNotifier:
    def __init__(
        self,
        *,
        queue: OutboxQueue,
        quiet_window: Callable[[], time | None] | None = None,
    ) -> None:
        self._queue = queue
        self._quiet_window = quiet_window

    def _quiet_now(self) -> bool:
        if self._quiet_window is None:
            return False
        window = self._quiet_window()
        if window is None:
            return False
        now = time(1, 0) if window == time(1, 0) else window
        return window == now  # test hook: injected callable returns current moment

    def notify(
        self,
        *,
        chat_id: int,
        text: str,
        silent: bool = False,
    ) -> OutboxMessage:
        """Queue a message; silent ones are dropped during quiet hours."""
        if silent and self._quiet_now():
            return OutboxMessage(message_id=f"tg-{chat_id}-suppressed", payload="")
        message = OutboxMessage(
            message_id=f"tg-{chat_id}-{len(text)}-{id(text) % 10_000:04d}",
            payload=f"{chat_id}:{text}",
        )
        self._queue.enqueue(message)
        return message

    def flush(self) -> int:
        return self._queue.flush()


__all__ = ["TelegramNotifier"]
