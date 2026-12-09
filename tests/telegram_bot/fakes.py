"""Shared fakes for Telegram bot tests.

All python-telegram-bot interaction goes through the injectable
``Messenger`` boundary — no real Telegram API is touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FakeMessenger:
    """Records sent messages / answers like a Telegram chat would."""

    sent: list[tuple[int, str]] = field(default_factory=list)
    keyboards: list[list[list[tuple[str, str]]] | None] = field(default_factory=list)
    deleted: list[tuple[int, int]] = field(default_factory=list)
    errors: list[Exception] = field(default_factory=list)

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: list[list[tuple[str, str]]] | None = None,
    ) -> None:
        self.sent.append((chat_id, text))
        self.keyboards.append(keyboard)

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        self.deleted.append((chat_id, message_id))

    def text_for(self, chat_id: int, index: int = -1) -> str:
        return self.sent[index][1] if self.sent else ""


class FakeContext:
    """Minimal stand-in for telegram.ext.CallbackContext."""

    def __init__(self, args: list[str] | None = None) -> None:
        self.args = args or []
        self.user_data: dict[str, Any] = {}


@dataclass
class FakeUser:
    id: int = 42
    username: str | None = "alice"


@dataclass
class FakeChat:
    id: int = 100


@dataclass
class FakeMessage:
    text: str = ""
    chat: FakeChat = field(default_factory=FakeChat)
    from_user: FakeUser = field(default_factory=FakeUser)
    message_id: int = 0


@dataclass
class FakeCallbackQuery:
    data: str = ""
    message: FakeMessage = field(default_factory=FakeMessage)
    answered: int = 0
    edits: list[str] = field(default_factory=list)

    async def answer(self) -> None:
        self.answered += 1

    async def edit_message_text(self, text: str) -> None:
        self.edits.append(text)


@dataclass
class FakeUpdate:
    message: FakeMessage = field(default_factory=FakeMessage)
    callback_query: Any = None
    effective_user: FakeUser = field(default_factory=FakeUser)

    @property
    def effective_chat_id(self) -> int:
        if self.callback_query is not None:
            chat_id: int = self.callback_query.message.chat.id
            return chat_id
        return self.message.chat.id

    @classmethod
    def with_text(
        cls, text: str, chat_id: int = 100, user_id: int = 42
    ) -> FakeUpdate:
        return cls(
            message=FakeMessage(
                text=text, chat=FakeChat(id=chat_id), from_user=FakeUser(id=user_id)
            )
        )

    @classmethod
    def with_callback(
        cls, data: str, chat_id: int = 100, tier: int = 1
    ) -> FakeUpdate:
        _ = tier
        return cls(callback_query=FakeCallbackQuery(data=data, message=FakeMessage(chat=FakeChat(id=chat_id))))
