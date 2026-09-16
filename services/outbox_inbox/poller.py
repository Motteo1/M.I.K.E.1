"""IMAP inbox poller (§2.3 inbox_message).

``InboxPoller`` sits behind an injectable ``ImapClient`` protocol so
tests never talk to a real IMAP server.  UIDs already seen are skipped;
new messages are returned as ``PolledEmail`` records ready to persist
into ``inbox_message`` rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime


@dataclass(frozen=True)
class PolledEmail:
    uid: str
    sender: str
    recipients: list[str]
    subject: str
    body_plain: str | None
    received_at: datetime
    body_html: str | None = None
    thread_id: str | None = None


class ImapClient(Protocol):
    def poll(self) -> list[PolledEmail]: ...

    def mark_processed(self, uid: str) -> None: ...


class InboxPoller:
    def __init__(
        self,
        *,
        client: ImapClient,
        seen_uids: set[str],
    ) -> None:
        self._client = client
        self._seen = seen_uids

    def poll_once(self) -> list[PolledEmail]:
        """Fetch new messages, skipping UIDs we've already ingested."""
        new: list[PolledEmail] = []
        for email in self._client.poll():
            if email.uid in self._seen:
                continue
            self._seen.add(email.uid)
            new.append(email)
        return new

    def mark_processed(self, uid: str) -> None:
        self._client.mark_processed(uid)


__all__ = ["ImapClient", "InboxPoller", "PolledEmail"]
