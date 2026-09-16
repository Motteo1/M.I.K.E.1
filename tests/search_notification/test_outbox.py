"""Tests for the connectivity-aware outbox (ARCHITECTURE.md §2.6, §3.15).

The outbox buffers outbound messages while offline and flushes them in
order once connectivity returns.  Delivery goes through an injectable
transport; nothing writes directly to PostgreSQL outside its session.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from services.search_notification.outbox import (
    OutboxMessage,
    OutboxQueue,
    Transport,
)


@dataclass
class FakeTransport(Transport):
    sent: list[str] = field(default_factory=list)
    fail_next: int = 0

    def deliver(self, payload: str) -> bool:
        if self.fail_next > 0:
            self.fail_next -= 1
            return False
        self.sent.append(payload)
        return True


def _msg(text: str = "hello", attempts: int = 0) -> OutboxMessage:
    return OutboxMessage(message_id=f"m-{text}", payload=text, attempts=attempts)


class TestQueueing:
    def test_offline_messages_queue_in_order(self) -> None:
        queue = OutboxQueue(transport=FakeTransport(), connected=False)
        queue.enqueue(_msg("first"))
        queue.enqueue(_msg("second"))
        queue.enqueue(_msg("third"))
        assert queue.pending_count == 3
        assert queue.peek_order()[0].payload == "first"

    def test_connected_enqueue_delivers_on_flush(self) -> None:
        transport = FakeTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        queue.enqueue(_msg("direct"))
        assert transport.sent == []  # buffered, not sent synchronously
        assert queue.flush() == 1
        assert transport.sent == ["direct"]
        assert queue.pending_count == 0

    def test_offline_then_flush_on_reconnect(self) -> None:
        transport = FakeTransport()
        queue = OutboxQueue(transport=transport, connected=False)
        queue.enqueue(_msg("a"))
        queue.enqueue(_msg("b"))
        queue.set_connected(True)
        delivered = queue.flush()
        assert delivered == 2
        assert transport.sent == ["a", "b"]

    def test_flush_empty_queue(self) -> None:
        queue = OutboxQueue(transport=FakeTransport(), connected=True)
        assert queue.flush() == 0

    def test_flush_while_still_offline_delivers_nothing(self) -> None:
        transport = FakeTransport()
        queue = OutboxQueue(transport=transport, connected=False)
        queue.enqueue(_msg("held"))
        assert queue.flush() == 0
        assert transport.sent == []


class TestRetry:
    def test_failed_delivery_keeps_message_and_counts_attempt(self) -> None:
        transport = FakeTransport(fail_next=1)
        queue = OutboxQueue(transport=transport, connected=True)
        queue.enqueue(_msg("retry-me"))
        delivered = queue.flush()
        assert delivered == 0
        assert queue.pending_count == 1
        assert queue.peek_order()[0].attempts == 1

    def test_retry_eventually_succeeds(self) -> None:
        transport = FakeTransport(fail_next=2)
        queue = OutboxQueue(transport=transport, connected=True)
        queue.enqueue(_msg("keep-trying"))
        queue.flush()
        queue.flush()
        delivered = queue.flush()
        assert delivered == 1
        assert transport.sent == ["keep-trying"]

    def test_max_attempts_moves_to_dead_letters(self) -> None:
        transport = FakeTransport(fail_next=100)
        queue = OutboxQueue(transport=transport, connected=True, max_attempts=3)
        queue.enqueue(_msg("doomed"))
        for _ in range(3):
            queue.flush()
        assert queue.pending_count == 0
        assert queue.dead_letter_count == 1

    def test_order_preserved_across_partial_failure(self) -> None:
        transport = FakeTransport(fail_next=1)
        queue = OutboxQueue(transport=transport, connected=True)
        queue.enqueue(_msg("m1"))
        queue.enqueue(_msg("m2"))
        queue.flush()
        queue.flush()
        assert transport.sent == ["m1", "m2"]


class TestConnectivity:
    def test_reconnect_then_flush_delivers_backlog(self) -> None:
        transport = FakeTransport()
        queue = OutboxQueue(transport=transport, connected=False)
        queue.enqueue(_msg("queued-while-offline"))
        queue.set_connected(True)
        assert transport.sent == []  # flush is explicit, not automatic
        assert queue.flush() == 1
        assert transport.sent == ["queued-while-offline"]

    def test_disconnect_stops_immediate_delivery(self) -> None:
        transport = FakeTransport()
        queue = OutboxQueue(transport=transport, connected=True)
        queue.set_connected(False)
        queue.enqueue(_msg("after-drop"))
        assert transport.sent == []
        assert queue.pending_count == 1


class TestMessageModel:
    def test_message_defaults(self) -> None:
        msg = OutboxMessage(message_id="x", payload="p")
        assert msg.attempts == 0
        assert msg.max_attempts is None

    def test_per_message_max_attempts_override(self) -> None:
        transport = FakeTransport(fail_next=100)
        queue = OutboxQueue(transport=transport, connected=True, max_attempts=10)
        queue.enqueue(OutboxMessage(message_id="fast-dead", payload="x", max_attempts=1))
        queue.flush()
        queue.flush()
        assert queue.dead_letter_count == 1
        assert queue.pending_count == 0


@pytest.mark.parametrize("count", [1, 5, 25])
def test_bulk_queue_and_flush(count: int) -> None:
    transport = FakeTransport()
    queue = OutboxQueue(transport=transport, connected=False)
    for i in range(count):
        queue.enqueue(_msg(f"m{i}"))
    queue.set_connected(True)
    assert queue.flush() == count
    assert len(transport.sent) == count
