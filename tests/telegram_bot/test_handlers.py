"""Telegram Bot handler tests (ARCHITECTURE.md §4.2 auth matrix, §2.1 user table).

9 commands: /start /help /status /approvals /approve /reject /quiet /pin /unlink.
Inline approval buttons call the same approval bridge as text commands.
"""

from __future__ import annotations

import pytest

from services.telegram_bot.handlers import (
    CommandError,
    TelegramHandlers,
    build_inline_keyboard,
)
from tests.telegram_bot.fakes import (
    FakeContext,
    FakeMessenger,
    FakeUpdate,
)


class RecordingDedup:
    """Dedup double: always reports the decision as already seen."""

    def __init__(self) -> None:
        self.keys: list[str] = []

    def seen(self, key: str) -> bool:
        self.keys.append(key)
        return True


class StubAuthorizer:
    """Configurable authorizer: map of chat_id → auth failure/None."""

    def __init__(self, failures: dict[int, str] | None = None) -> None:
        self.failures = failures or {}
        self.checked: list[tuple[int, str]] = []
        self.pins: dict[int, str] = {}

    async def check_tier2(
        self, chat_id: int, *, pin: str | None, password: str | None
    ) -> None:
        self.checked.append((chat_id, pin or password or ""))
        if chat_id in self.failures:
            raise CommandError(self.failures[chat_id])

    def set_pin(self, *, chat_id: int, pin: str) -> None:
        self.pins[chat_id] = pin


@pytest.fixture()
def messenger() -> FakeMessenger:
    return FakeMessenger()


@pytest.fixture()
def authorizer() -> StubAuthorizer:
    return StubAuthorizer()


@pytest.fixture()
def handlers(
    messenger: FakeMessenger, authorizer: StubAuthorizer
) -> TelegramHandlers:
    return TelegramHandlers(messenger=messenger, authorizer=authorizer)  # type: ignore[arg-type]


def _update(text: str, chat_id: int = 100, user_id: int = 42) -> FakeUpdate:
    return FakeUpdate.with_text(text, chat_id=chat_id, user_id=user_id)


class TestNineCommandsRegistered:
    def test_ten_commands_defined(self) -> None:
        assert len(TelegramHandlers.COMMANDS) == 10

    def test_expected_command_names(self) -> None:
        assert set(TelegramHandlers.COMMANDS) == {
            "link",
            "start",
            "help",
            "status",
            "approvals",
            "approve",
            "reject",
            "quiet",
            "pin",
            "unlink",
        }

    @pytest.mark.parametrize(
        ("command", "handler_name"),
        [
            ("start", "cmd_start"),
            ("help", "cmd_help"),
            ("status", "cmd_status"),
            ("approvals", "cmd_approvals"),
            ("approve", "cmd_approve"),
            ("reject", "cmd_reject"),
            ("quiet", "cmd_quiet"),
            ("pin", "cmd_pin"),
            ("unlink", "cmd_unlink"),
        ],
    )
    def test_command_routes_to_handler(
        self, handlers: TelegramHandlers, command: str, handler_name: str
    ) -> None:
        assert hasattr(handlers, handler_name)
        dispatch = handlers.get_dispatcher()
        assert command in dispatch


class TestStartAndHelp:
    async def test_start_greets_unlinked(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_start(_update("/start"), FakeContext())
        assert "not linked" in messenger.text_for(100).lower()

    async def test_start_greets_linked(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.linked_chat_ids = {100}
        await handlers.cmd_start(_update("/start"), FakeContext())
        assert "linked" in messenger.text_for(100).lower()

    async def test_help_lists_nine_commands(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_help(_update("/help"), FakeContext())
        text = messenger.text_for(100)
        for cmd in TelegramHandlers.COMMANDS:
            assert f"/{cmd}" in text


class TestStatus:
    async def test_status_reports_summary(
        self,
        handlers: TelegramHandlers,
        messenger: FakeMessenger,
    ) -> None:
        handlers.status_fn = lambda: {"pending": 3, "dead_letters": 1}
        await handlers.cmd_status(_update("/status"), FakeContext())
        text = messenger.text_for(100)
        assert "3" in text
        assert "1" in text

    async def test_status_without_data_source(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_status(_update("/status"), FakeContext())
        assert "unavailable" in messenger.text_for(100).lower()


class TestApprovalsList:
    async def test_approvals_lists_pending(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.list_pending_fn = lambda: [
            {"id": "a1", "summary": "Deploy tool X", "tier": 2},
            {"id": "a2", "summary": "Send email", "tier": 1},
        ]
        await handlers.cmd_approvals(_update("/approvals"), FakeContext())
        text = messenger.text_for(100)
        assert "Deploy tool X" in text
        assert "a1" in text
        keyboard = messenger.keyboards[-1]
        assert keyboard is not None
        flat = [label for row in keyboard for label, _data in row]
        assert any("Approve" in label for label in flat)
        assert any("a1" in data for row in keyboard for _label, data in row)

    async def test_approvals_empty(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.list_pending_fn = lambda: []
        await handlers.cmd_approvals(_update("/approvals"), FakeContext())
        assert "no pending" in messenger.text_for(100).lower()


class TestApproveReject:
    async def test_approve_requires_id(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_approve(_update("/approve"), FakeContext(args=[]))
        assert "usage" in messenger.text_for(100).lower()

    async def test_approve_calls_bridge(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[tuple[str, str, int]] = []
        def _approve(rid: str, chat: int, tier: int) -> dict[str, bool]:
            calls.append((rid, "approve", chat))
            return {"ok": True}

        handlers.approve_fn = _approve
        await handlers.cmd_approve(
            _update("/approve a1"), FakeContext(args=["a1"])
        )
        assert calls == [("a1", "approve", 100)]
        assert "approved" in messenger.text_for(100).lower()

    async def test_reject_with_reason(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[tuple[str, str]] = []
        def _reject(rid: str, chat: int, reason: str) -> dict[str, bool]:
            calls.append((rid, reason))
            return {"ok": True}

        handlers.reject_fn = _reject
        await handlers.cmd_reject(
            _update("/reject a1 bad idea"), FakeContext(args=["a1", "bad", "idea"])
        )
        assert calls == [("a1", "bad idea")]

    async def test_reject_unknown_id(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.reject_fn = lambda rid, chat, reason: (_ for _ in ()).throw(
            KeyError(rid)
        )
        await handlers.cmd_reject(
            _update("/reject ghost"), FakeContext(args=["ghost"])
        )
        assert "not found" in messenger.text_for(100).lower()


class TestPinCommand:
    async def test_pin_sets_tier2_credential(
        self, handlers: TelegramHandlers, authorizer: StubAuthorizer
    ) -> None:
        stored: list[tuple[int, str]] = []
        handlers.set_pin_fn = lambda chat_id, pin: stored.append((chat_id, pin))
        await handlers.cmd_pin(
            _update("/pin 1234"), FakeContext(args=["1234"])
        )
        assert stored == [(100, "1234")]
        assert authorizer.pins == {100: "1234"}
        assert handlers.set_pin_fn_calls == [(100, "1234")]

    async def test_pin_missing_arg(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_pin(_update("/pin"), FakeContext(args=[]))
        assert "usage" in messenger.text_for(100).lower()

    async def test_pin_too_short(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_pin(_update("/pin 12"), FakeContext(args=["12"]))
        assert "4 digits" in messenger.text_for(100).lower()


class TestQuietHours:
    async def test_quiet_sets_window(
        self, handlers: TelegramHandlers
    ) -> None:
        await handlers.cmd_quiet(
            _update("/quiet 23:00 07:00"),
            FakeContext(args=["23:00", "07:00"]),
        )
        assert handlers.quiet_calls == [(100, "23:00", "07:00")]

    async def test_quiet_off(
        self, handlers: TelegramHandlers
    ) -> None:
        await handlers.cmd_quiet(_update("/quiet off"), FakeContext(args=["off"]))
        assert handlers.quiet_calls == [(100, None, None)]

    async def test_quiet_invalid_format(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_quiet(
            _update("/quiet 25:99 07:00"),
            FakeContext(args=["25:99", "07:00"]),
        )
        assert "hh:mm" in messenger.text_for(100).lower()


class TestUnlink:
    async def test_unlink_clears_binding(
        self, handlers: TelegramHandlers
    ) -> None:
        handlers.linked_chat_ids = {100}
        await handlers.cmd_unlink(_update("/unlink"), FakeContext())
        assert 100 not in handlers.linked_chat_ids
        assert handlers.unlink_calls == [100]


class TestInlineApproval:
    async def test_inline_keyboard_layout(self) -> None:
        keyboard = build_inline_keyboard("a1", tier=2)
        assert keyboard == [
            [("✅ Approve a1", "approve:a1"), ("❌ Reject a1", "reject:a1")]
        ]

    async def test_inline_callback_approves(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[tuple[str, str, int]] = []
        def _approve(rid: str, chat: int, tier: int) -> dict[str, bool]:
            calls.append((rid, "approve", chat))
            return {"ok": True}

        handlers.approve_fn = _approve
        update = FakeUpdate.with_callback("approve:a1")
        await handlers.on_callback(update, FakeContext())
        assert calls == [("a1", "approve", 100)]
        assert any("approved" in t.lower() for t in update.callback_query.edits)

    async def test_inline_callback_rejects(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[tuple[str, str]] = []
        def _reject(rid: str, chat: int, reason: str) -> dict[str, bool]:
            calls.append((rid, reason))
            return {"ok": True}

        handlers.reject_fn = _reject
        update = FakeUpdate.with_callback("reject:a1")
        await handlers.on_callback(update, FakeContext())
        assert calls == [("a1", "")]

    async def test_inline_tier3_blocked(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.approve_fn = lambda rid, chat, tier: (_ for _ in ()).throw(
            CommandError("tier 3 requires password re-entry")
        )
        update = FakeUpdate.with_callback("approve:a3", tier=3)
        await handlers.on_callback(update, FakeContext())
        assert "tier 3" in messenger.text_for(100).lower()


class TestDefensiveBranches:
    """P3-T01 coverage: None-bridge guards, unknown callbacks, dedup, KeyError paths."""

    async def test_approvals_without_data_source(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_approvals(_update("/approvals"), FakeContext())
        assert "unavailable" in messenger.text_for(100).lower()

    async def test_reject_without_args(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_reject(_update("/reject"), FakeContext(args=[]))
        assert "usage" in messenger.text_for(100).lower()

    async def test_reject_without_bridge(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_reject(
            _update("/reject a1"), FakeContext(args=["a1"])
        )
        assert "unavailable" in messenger.text_for(100).lower()

    async def test_quiet_off_calls_injected_fn(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[tuple[int, str | None, str | None]] = []
        handlers.quiet_fn = lambda chat, start, end: calls.append((chat, start, end))
        await handlers.cmd_quiet(_update("/quiet off"), FakeContext(args=["off"]))
        assert calls == [(100, None, None)]
        assert handlers.quiet_calls == [(100, None, None)]
        assert "disabled" in messenger.text_for(100).lower()

    async def test_quiet_wrong_arg_count(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_quiet(
            _update("/quiet 23:00"), FakeContext(args=["23:00"])
        )
        assert "usage" in messenger.text_for(100).lower()

    async def test_quiet_sets_window_calls_injected_fn(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[tuple[int, str | None, str | None]] = []
        handlers.quiet_fn = lambda chat, start, end: calls.append((chat, start, end))
        await handlers.cmd_quiet(
            _update("/quiet 22:30 06:30"),
            FakeContext(args=["22:30", "06:30"]),
        )
        assert calls == [(100, "22:30", "06:30")]
        assert handlers.quiet_calls == [(100, "22:30", "06:30")]
        assert "quiet hours set" in messenger.text_for(100).lower()

    async def test_pin_without_storage(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_pin(
            _update("/pin 1234"), FakeContext(args=["1234"])
        )
        assert "unavailable" in messenger.text_for(100).lower()

    async def test_unlink_calls_injected_fn(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        calls: list[int] = []
        handlers.unlink_fn = calls.append
        await handlers.cmd_unlink(_update("/unlink"), FakeContext())
        assert calls == [100]
        assert handlers.unlink_calls == [100]
        assert "unlinked" in messenger.text_for(100).lower()

    async def test_callback_malformed_data(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        update = FakeUpdate.with_callback("no-colon-here")
        await handlers.on_callback(update, FakeContext())
        assert "unknown button" in messenger.text_for(100).lower()

    async def test_callback_unknown_action(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        update = FakeUpdate.with_callback("snooze:a1")
        await handlers.on_callback(update, FakeContext())
        assert "unknown button" in messenger.text_for(100).lower()

    async def test_decide_dedup_hit(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.dedup = RecordingDedup()
        handlers.approve_fn = lambda rid, chat, tier: {"ok": True}
        await handlers.cmd_approve(
            _update("/approve a1"), FakeContext(args=["a1"])
        )
        assert handlers.dedup.keys == ["decision:telegram:a1"]
        assert "already decided" in messenger.text_for(100).lower()

    async def test_decide_approve_without_bridge(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        await handlers.cmd_approve(
            _update("/approve a1"), FakeContext(args=["a1"])
        )
        assert "unavailable" in messenger.text_for(100).lower()

    async def test_decide_approve_unknown_id(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.approve_fn = lambda rid, chat, tier: (_ for _ in ()).throw(
            KeyError(rid)
        )
        await handlers.cmd_approve(
            _update("/approve ghost"), FakeContext(args=["ghost"])
        )
        assert "not found" in messenger.text_for(100).lower()

    async def test_decide_reject_without_bridge(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.reject_fn = None
        handlers.approve_fn = lambda rid, chat, tier: (_ for _ in ()).throw(
            CommandError("force reject path")
        )
        update = FakeUpdate.with_callback("reject:a1")
        await handlers.on_callback(update, FakeContext())
        assert "unavailable" in messenger.text_for(100).lower()

    async def test_decide_reject_unknown_id(
        self, handlers: TelegramHandlers, messenger: FakeMessenger
    ) -> None:
        handlers.reject_fn = lambda rid, chat, reason: (_ for _ in ()).throw(
            KeyError(rid)
        )
        update = FakeUpdate.with_callback("reject:ghost")
        await handlers.on_callback(update, FakeContext())
        assert "not found" in messenger.text_for(100).lower()
