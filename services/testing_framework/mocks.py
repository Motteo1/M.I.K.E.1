"""Testing Framework mocks (P2-T22, Enhancement 10).

In-memory stand-ins for external systems so scenario tests run air-gapped:
``MockOllama`` (LLM), ``MockTelegramBot`` (approval channel), ``MockSmtpClient``
+ ``MockImapClient`` (email).  Failure modes are programmable.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from re import Pattern

__all__ = [
    "ImapMail",
    "MockImapClient",
    "MockOllama",
    "MockSmtpClient",
    "MockTelegramBot",
    "OllamaCall",
    "TelegramOutbound",
    "mock_ollama_fn",
]


# ── Ollama ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OllamaCall:
    model: str
    prompt: str


type Responder = str | Callable[[str], str]  # type alias (runtime string form)


class MockOllama:
    """Programmable LLM: regex/exact prompt keys → canned responses."""

    def __init__(
        self,
        *,
        responses: dict[str | Pattern[str], Responder] | None = None,
        default: str = "",
        fail: bool = False,
    ) -> None:
        self._responses = responses or {}
        self._default = default
        self._fail = fail
        self.calls: list[OllamaCall] = []

    def generate(self, *, model: str, prompt: str) -> str:
        self.calls.append(OllamaCall(model=model, prompt=prompt))
        if self._fail:
            raise RuntimeError("ollama unavailable")
        for pattern, responder in self._responses.items():
            rx = re.compile(pattern) if isinstance(pattern, str) else pattern
            if rx.search(prompt):
                result: str = responder(prompt) if callable(responder) else responder
                return result
        return self._default


def mock_ollama_fn(ollama: MockOllama) -> Callable[[str, str], str]:
    """Adapt to the ``(model, prompt) -> str`` callable seam."""
    return lambda model, prompt: ollama.generate(model=model, prompt=prompt)


# ── Telegram ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TelegramOutbound:
    chat_id: int
    text: str
    silent: bool = False


class MockTelegramBot:
    """Records outbound messages, taps, and dedups updates."""

    def __init__(self) -> None:
        self.outbound: list[TelegramOutbound] = []
        self.callbacks: list[tuple[str, str]] = []
        self._seen_update_ids: set[int] = set()

    def send_message(self, *, chat_id: int, text: str, silent: bool = False) -> None:
        self.outbound.append(TelegramOutbound(chat_id=chat_id, text=text, silent=silent))

    def tap_inline_button(self, *, chat_id: int, request_id: str, decision: str) -> None:
        self.callbacks.append((request_id, decision))

    def push_update(self, *, update_id: int, text: str) -> bool:
        """Returns True if accepted, False when deduplicated."""
        if update_id in self._seen_update_ids:
            return False
        self._seen_update_ids.add(update_id)
        self.send_message(chat_id=0, text=text)
        return True


# ── SMTP / IMAP ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SmtpRecord:
    recipient: str
    subject: str
    body: str


@dataclass(frozen=True)
class ImapMail:
    sender: str
    subject: str
    body: str


class MockSmtpClient:
    """Satisfies the ``SmtpClient`` protocol; can fail after N sends."""

    def __init__(self, *, fail_after: int | None = None) -> None:
        self.sent: list[SmtpRecord] = []
        self._fail_after = fail_after

    def send(self, recipient: str, subject: str, body: str) -> None:
        if self._fail_after is not None and len(self.sent) >= self._fail_after:
            raise ConnectionError("mock SMTP connection refused")
        self.sent.append(SmtpRecord(recipient=recipient, subject=subject, body=body))


class MockImapClient:
    """Deliver + fetch-unread inbox semantics."""

    def __init__(self) -> None:
        self._inbox: list[ImapMail] = []

    def deliver(self, *, sender: str, subject: str, body: str) -> None:
        self._inbox.append(ImapMail(sender=sender, subject=subject, body=body))

    def fetch_unread(self) -> list[ImapMail]:
        unread, self._inbox = self._inbox, []
        return unread
