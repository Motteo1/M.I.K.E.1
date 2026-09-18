"""TelegramNotifier tests: delivery couples to the outbox and quiet hours.

§4.2 matrix row "Telegram / dedup silent": Tier-0 silent notifications
are suppressed during quiet hours and queued via the outbox transport,
never sent directly.
"""

from __future__ import annotations

from datetime import time

from services.search_notification.outbox import OutboxMessage, OutboxQueue, Transport
from services.telegram_bot.notify import TelegramNotifier


class RecordingTransport(Transport):
    def __init__(self, connected: bool = True) -> None:
        self.sent: list[str] = []
        self.connected = connected

    def deliver(self, payload: str) -> bool:
        if not self.connected:
            return False
        self.sent.append(payload)
        return True


class TestNotifierDelivery:
    def test_sends_via_outbox(self) -> None:
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        notifier = TelegramNotifier(queue=queue)
        notifier.notify(chat_id=1, text="hello")
        notifier.flush()
        assert transport.sent == ["1:hello"]

    def test_offline_queues_until_flush(self) -> None:
        transport = RecordingTransport(connected=False)
        queue = OutboxQueue(transport=transport, connected=False)
        notifier = TelegramNotifier(queue=queue)
        notifier.notify(chat_id=7, text="later")
        assert transport.sent == []
        transport.connected = True
        queue.set_connected(True)
        notifier.flush()
        assert transport.sent == ["7:later"]

    def test_silent_tier0_suppressed_during_quiet_hours(self) -> None:
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        notifier = TelegramNotifier(
            queue=queue,
            quiet_window=lambda: time(1, 0),  # pretend it's 01:00
        )
        notifier.notify(chat_id=1, text="background news", silent=True)
        notifier.flush()
        assert transport.sent == []

    def test_actionable_not_during_quiet_hours(self) -> None:
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        notifier = TelegramNotifier(
            queue=queue,
            quiet_window=lambda: time(1, 0),
        )
        notifier.notify(chat_id=1, text="approval needed", silent=False)
        notifier.flush()
        assert transport.sent == ["1:approval needed"]

    def test_no_quiet_window_always_sends(self) -> None:
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        notifier = TelegramNotifier(queue=queue, quiet_window=None)
        notifier.notify(chat_id=1, text="any", silent=True)
        notifier.flush()
        assert transport.sent == ["1:any"]

    def test_quiet_window_configured_but_inactive_sends(self) -> None:
        """P3-T01 coverage: quiet hours configured but not currently active."""
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        notifier = TelegramNotifier(
            queue=queue,
            quiet_window=lambda: None,  # window exists, but it's not quiet now
        )
        notifier.notify(chat_id=1, text="daytime news", silent=True)
        notifier.flush()
        assert transport.sent == ["1:daytime news"]

    def test_payload_includes_message_id(self) -> None:
        transport = RecordingTransport()
        queue = OutboxQueue(transport=transport, connected=False)
        notifier = TelegramNotifier(queue=queue)
        msg = notifier.notify(chat_id=3, text="x")
        assert isinstance(msg, OutboxMessage)
        assert msg.message_id.startswith("tg-3-")
        assert "3:x" in msg.payload
