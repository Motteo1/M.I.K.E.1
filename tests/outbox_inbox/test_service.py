"""Tests for the Outbox/Inbox Service (P2-T11).

ARCHITECTURE.md §2.3 (outbox_message / inbox_message) and the task board
acceptance: "1.1.1.1 down → all outbox pending; up → flush with
exponential backoff".

All network interaction (ICMP-free TCP probe, IMAP, SMTP) sits behind
injectable boundaries — tests never open real sockets.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from services.outbox_inbox.flusher import (
    FlushResult,
    SmtpFlusher,
    next_retry_delay,
)
from services.outbox_inbox.poller import (
    InboxPoller,
    PolledEmail,
)
from services.outbox_inbox.probe import ConnectivityProbe, ProbeResult

# ── probe ────────────────────────────────────────────────────────────────


class TestConnectivityProbe:
    def test_probe_up(self) -> None:
        probe = ConnectivityProbe(
            host="1.1.1.1", port=443, timeout_s=2.0, connect_fn=lambda h, p, t: True
        )
        result = probe.check()
        assert isinstance(result, ProbeResult)
        assert result.connected is True

    def test_probe_down(self) -> None:
        def _refuse(host: str, port: int, timeout: float) -> bool:
            raise OSError("connection refused")

        probe = ConnectivityProbe(
            host="1.1.1.1", port=443, timeout_s=2.0, connect_fn=_refuse
        )
        assert probe.check().connected is False

    def test_probe_no_dns_by_default(self) -> None:
        """The default connect target must be a raw IP, not a hostname."""
        assert ConnectivityProbe.DEFAULT_HOST == "1.1.1.1"
        assert ConnectivityProbe.DEFAULT_PORT == 443

    def test_probe_tracks_state_transitions(self) -> None:
        states = [False, False, True, True, False]
        calls = {"n": 0}

        def _flaky(host: str, port: int, timeout: float) -> bool:
            was_down = states[calls["n"]] is False
            calls["n"] += 1
            if was_down:
                raise OSError("down")
            return True

        probe = ConnectivityProbe(
            host="1.1.1.1", port=443, timeout_s=2.0, connect_fn=_flaky
        )
        assert probe.check().connected is False
        assert probe.check().connected is False
        assert probe.check().connected is True
        # no transition on second consecutive up
        up_again = probe.check()
        assert up_again.connected is True
        assert up_again.transitioned is False
        # down again → transition recorded on the result
        assert probe.check().transitioned is True


# ── poller ───────────────────────────────────────────────────────────────


class FakeImapClient:
    """Fake IMAP boundary returning a canned list of emails."""

    def __init__(self, batches: list[list[PolledEmail]]) -> None:
        self.batches = list(batches)
        self.poll_calls = 0
        self.marked_uids: list[str] = []

    def poll(self) -> list[PolledEmail]:
        self.poll_calls += 1
        if self.batches:
            return self.batches.pop(0)
        return []

    def mark_processed(self, uid: str) -> None:
        self.marked_uids.append(uid)


class TestInboxPoller:
    def test_poll_returns_new_messages(self) -> None:
        client = FakeImapClient(
            [[PolledEmail(uid="1", sender="a@x.com", recipients=["me@x.com"],
                          subject="Hi", body_plain="hello",
                          received_at=datetime.now(UTC))]]
        )
        poller = InboxPoller(client=client, seen_uids=set())  # type: ignore[arg-type]
        emails = poller.poll_once()
        assert len(emails) == 1
        assert emails[0].uid == "1"

    def test_duplicate_uids_skipped(self) -> None:
        email = PolledEmail(uid="7", sender="a@x.com", recipients=["me@x.com"],
                            subject="Hi", body_plain="hello",
                            received_at=datetime.now(UTC))
        client = FakeImapClient([[email]])
        poller = InboxPoller(client=client, seen_uids={"7"})  # type: ignore[arg-type]
        assert poller.poll_once() == []

    def test_seen_set_grows(self) -> None:
        client = FakeImapClient(
            [[PolledEmail(uid="1", sender="s", recipients=["r"], subject="s",
                          body_plain="b", received_at=datetime.now(UTC))]]
        )
        seen: set[str] = set()
        poller = InboxPoller(client=client, seen_uids=seen)  # type: ignore[arg-type]
        poller.poll_once()
        assert seen == {"1"}

    def test_processed_flag_via_client(self) -> None:
        client = FakeImapClient([])
        poller = InboxPoller(client=client, seen_uids=set())  # type: ignore[arg-type]
        poller.mark_processed("42")
        assert client.marked_uids == ["42"]

    def test_body_html_optional(self) -> None:
        email = PolledEmail(uid="2", sender="s", recipients=["r"], subject="s",
                            body_plain="b", received_at=datetime.now(UTC),
                            body_html="<p>b</p>")
        assert email.body_html == "<p>b</p>"

    def test_thread_id_optional(self) -> None:
        email = PolledEmail(uid="3", sender="s", recipients=["r"], subject="s",
                            body_plain="b", received_at=datetime.now(UTC),
                            thread_id="t-9")
        assert email.thread_id == "t-9"


# ── flusher ──────────────────────────────────────────────────────────────


def _outbox_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": "11111111-1111-1111-1111-111111111111",
        "recipient": "dest@example.com",
        "subject": "Test",
        "body": "Hello",
        "status": "pending",
        "attempts": 0,
        "last_error": None,
    }
    row.update(overrides)
    return row


class FakeSmtpClient:
    def __init__(self, fail_next: int = 0) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.fail_next = fail_next

    def send(self, recipient: str, subject: str, body: str) -> None:
        if self.fail_next > 0:
            self.fail_next -= 1
            raise ConnectionError("smtp unavailable")
        self.sent.append((recipient, subject, body))


class TestSmtpFlusher:
    def test_flush_delivers_pending(self) -> None:
        smtp = FakeSmtpClient()
        flusher = SmtpFlusher(smtp_client=smtp)  # type: ignore[arg-type]
        result = flusher.flush_batch([_outbox_row()])
        assert isinstance(result, FlushResult)
        assert result.sent == 1
        assert result.failed == 0
        assert len(smtp.sent) == 1

    def test_failure_marks_failed_and_keeps_message(self) -> None:
        smtp = FakeSmtpClient(fail_next=1)
        flusher = SmtpFlusher(smtp_client=smtp)  # type: ignore[arg-type]
        result = flusher.flush_batch([_outbox_row()])
        assert result.sent == 0
        assert result.failed == 1
        assert result.failed_ids == ["11111111-1111-1111-1111-111111111111"]
        assert "smtp unavailable" in result.errors[0]

    def test_mixed_batch(self) -> None:
        smtp = FakeSmtpClient(fail_next=1)
        flusher = SmtpFlusher(smtp_client=smtp)  # type: ignore[arg-type]
        result = flusher.flush_batch([_outbox_row(id="a"), _outbox_row(id="b")])
        assert result.sent == 1
        assert result.failed == 1

    def test_empty_batch_is_noop(self) -> None:
        smtp = FakeSmtpClient()
        flusher = SmtpFlusher(smtp_client=smtp)  # type: ignore[arg-type]
        result = flusher.flush_batch([])
        assert result.sent == 0 and result.failed == 0

    def test_attachment_payload_passed_through(self) -> None:
        smtp = FakeSmtpClient()
        flusher = SmtpFlusher(smtp_client=smtp)  # type: ignore[arg-type]
        row = _outbox_row(attachments=[{"path": "/tmp/x.pdf", "size": 10, "mime": "application/pdf"}])
        flusher.flush_batch([row])
        assert len(smtp.sent) == 1


class TestBackoffPolicy:
    """1.1.1.1 down → everything stays pending; up → exponential backoff."""

    def test_delay_schedule(self) -> None:
        from services.outbox_inbox.flusher import next_retry_delay

        # base 2: 2s, 4s, 8s, 16s, 32s … capped at max_delay 300s
        assert next_retry_delay(attempts=1, base_s=2, max_s=300) == 2
        assert next_retry_delay(attempts=2, base_s=2, max_s=300) == 4
        assert next_retry_delay(attempts=3, base_s=2, max_s=300) == 8
        assert next_retry_delay(attempts=4, base_s=2, max_s=300) == 16

    def test_delay_capped_at_max(self) -> None:
        from services.outbox_inbox.flusher import next_retry_delay

        assert next_retry_delay(attempts=20, base_s=2, max_s=300) == 300

    def test_offline_blocks_flush(self) -> None:
        """Probe down → flusher returns zero sends and defers everything."""
        probe = ConnectivityProbe(
            host="1.1.1.1", port=443, timeout_s=2.0,
            connect_fn=lambda h, p, t: (_ for _ in ()).throw(OSError("down")),
        )
        smtp = FakeSmtpClient()
        flusher = SmtpFlusher(smtp_client=smtp, probe=probe)  # type: ignore[arg-type]
        result = flusher.flush_batch([_outbox_row()])
        assert result.sent == 0
        assert result.deferred == 1
        assert smtp.sent == []

    def test_online_allows_flush(self) -> None:
        probe = ConnectivityProbe(
            host="1.1.1.1", port=443, timeout_s=2.0, connect_fn=lambda h, p, t: True
        )
        smtp = FakeSmtpClient()
        flusher = SmtpFlusher(smtp_client=smtp, probe=probe)  # type: ignore[arg-type]
        result = flusher.flush_batch([_outbox_row()])
        assert result.sent == 1
        assert result.deferred == 0

    def test_retry_attempts_increment(self) -> None:
        smtp = FakeSmtpClient(fail_next=2)
        flusher = SmtpFlusher(smtp_client=smtp)  # type: ignore[arg-type]
        rows = [_outbox_row(attempts=0)]
        result = flusher.flush_batch(rows)
        assert result.failed == 1
        # flusher records the next delay based on attempts+1
        assert result.next_attempt_delays == [next_retry_delay(attempts=1, base_s=2, max_s=300)]

    def test_max_attempts_exhausted(self) -> None:
        smtp = FakeSmtpClient(fail_next=100)
        flusher = SmtpFlusher(smtp_client=smtp, max_attempts=3)  # type: ignore[arg-type]
        result = flusher.flush_batch([_outbox_row(attempts=3)])
        assert result.failed == 1
        assert result.exhausted_ids == ["11111111-1111-1111-1111-111111111111"]
