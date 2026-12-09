"""Telegram tier flow, inline callbacks and /link (ARCHITECTURE.md §4.2).

The bot has no database access: every decision, read and write goes through
the gateway client. These tests pin the handler side of that contract:
inline buttons carry their own callback data, a tap is answered, the message
is edited, and Tier 2/3 ask for the PIN (and password) before deciding.
"""

from __future__ import annotations

from typing import Any

import pytest

from services.telegram_bot.handlers import TelegramHandlers
from tests.telegram_bot.fakes import FakeMessenger, FakeUpdate


class _Authorizer:
    def __init__(self) -> None:
        self.pins: dict[int, str] = {}

    def set_pin(self, *, chat_id: int, pin: str) -> None:
        self.pins[chat_id] = pin


@pytest.fixture()
def messenger() -> FakeMessenger:
    return FakeMessenger()


def _handlers(
    messenger: FakeMessenger,
    *,
    tier: int = 1,
    approve: Any = None,
    secure: Any = None,
    link: Any = None,
    status: Any = None,
) -> TelegramHandlers:
    return TelegramHandlers(
        messenger=messenger,
        authorizer=_Authorizer(),  # type: ignore[arg-type]
        list_pending_fn=lambda: [{"id": "a1", "tier": tier, "summary": "Do it"}],
        approve_fn=approve or (lambda rid, chat, tier: None),
        secure_approve_fn=secure,
        link_fn=link,
        status_fn=status,
    )


async def test_tier2_button_asks_for_pin_then_approves(
    messenger: FakeMessenger,
) -> None:
    calls: list[tuple[str, int, int, str, str | None]] = []
    handlers = _handlers(
        messenger,
        tier=2,
        secure=lambda rid, chat, tier, pin, password: calls.append(
            (rid, chat, tier, pin, password)
        ),
    )

    await handlers.on_callback(FakeUpdate.with_callback("approve:a1"), None)
    assert calls == []
    assert "PIN" in messenger.text_for(100)

    await handlers.on_text(FakeUpdate.with_text("1234"), None)
    assert calls == [("a1", 100, 2, "1234", None)]


async def test_tier3_asks_pin_then_password(messenger: FakeMessenger) -> None:
    calls: list[tuple[str, str | None]] = []
    handlers = _handlers(
        messenger,
        tier=3,
        secure=lambda rid, chat, tier, pin, password: calls.append((pin, password)),
    )

    await handlers.on_callback(FakeUpdate.with_callback("approve:a1"), None)
    assert "PIN" in messenger.text_for(100)

    await handlers.on_text(FakeUpdate.with_text("1234"), None)
    assert calls == []
    assert "password" in messenger.text_for(100).lower()

    await handlers.on_text(FakeUpdate.with_text("hunter2"), None)
    assert calls == [("1234", "hunter2")]


async def test_callback_answers_query_and_edits_the_message(
    messenger: FakeMessenger,
) -> None:
    handlers = _handlers(messenger, tier=1)
    update = FakeUpdate.with_callback("approve:a1")

    await handlers.on_callback(update, None)

    assert update.callback_query.answered == 1
    assert any("approved" in text for text in update.callback_query.edits)


async def test_link_command_uses_the_bridge(messenger: FakeMessenger) -> None:
    calls: list[tuple[int, str]] = []
    handlers = _handlers(
        messenger, link=lambda chat_id, code: calls.append((chat_id, code))
    )
    update = FakeUpdate.with_text("/link ABCD2345")
    context = type("Context", (), {"args": ["ABCD2345"]})()

    await handlers.cmd_link(update, context)

    assert calls == [(100, "ABCD2345")]
    assert "Linked" in messenger.text_for(100)


async def test_async_status_seam_is_awaited(messenger: FakeMessenger) -> None:
    async def status() -> dict[str, int]:
        return {"pending": 3, "open_tasks": 2}

    handlers = _handlers(messenger, status=status)
    await handlers.cmd_status(FakeUpdate.with_text("/status"), None)

    text = messenger.text_for(100)
    assert "pending: 3" in text
    assert "open_tasks: 2" in text


async def test_pin_command_deletes_the_message(messenger: FakeMessenger) -> None:
    handlers = TelegramHandlers(
        messenger=messenger,
        authorizer=_Authorizer(),  # type: ignore[arg-type]
        set_pin_fn=lambda chat_id, pin: None,
    )
    update = FakeUpdate.with_text("/pin 1234")
    update.message.message_id = 55
    context = type("Context", (), {"args": ["1234"]})()

    await handlers.cmd_pin(update, context)

    assert messenger.deleted == [(100, 55)]
    assert "PIN set" in messenger.text_for(100)
