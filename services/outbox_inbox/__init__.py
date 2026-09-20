"""Outbox/Inbox Service (P2-T11).

Connectivity probe (raw IP, no DNS), IMAP poll with UID dedup, SMTP
flush with exponential backoff — per ARCHITECTURE.md §2.3.
"""

from services.outbox_inbox.flusher import FlushResult, SmtpFlusher, next_retry_delay
from services.outbox_inbox.poller import ImapClient, InboxPoller, PolledEmail
from services.outbox_inbox.probe import ProbeResult, TcpConnectivityProbe

__all__ = [
    "FlushResult",
    "ImapClient",
    "InboxPoller",
    "PolledEmail",
    "ProbeResult",
    "SmtpFlusher",
    "TcpConnectivityProbe",
    "next_retry_delay",
]
