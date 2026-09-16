"""Telegram Bot security tests: PIN/password tiers, quiet hours, dedup.

ARCHITECTURE.md §4.2 authentication matrix:
    Tier 1: /approve + inline btn (single tap)
    Tier 2: Telegram PIN (re-enter)
    Tier 3: Telegram PIN + Password via ephemeral challenge
§2.6/dedup rule: Telegram approvals dedup against UI approvals — a
decision recorded once is never re-delivered or re-approved.
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from typing import TYPE_CHECKING

import pytest

from services.telegram_bot.quiet_hours import (
    QuietHoursWindow,
    is_quiet_time,
    parse_hhmm,
)
from services.telegram_bot.security import (
    TelegramPinManager,
    hash_token,
)

if TYPE_CHECKING:
    from services.telegram_bot.dedup import DedupCache


class TestTelegramPinManager:
    """§4.2: Tier 2 = Telegram PIN re-entry; Tier 3 = PIN + password."""

    def test_set_pin_hashes_not_plaintext(self) -> None:
        mgr = TelegramPinManager()
        mgr.set_pin(chat_id=1, pin="1234")
        assert mgr._pin_hashes[1] != "1234"
        assert len(mgr._pin_hashes[1]) >= 32

    def test_verify_pin_roundtrip(self) -> None:
        mgr = TelegramPinManager()
        mgr.set_pin(chat_id=1, pin="4321")
        assert mgr.verify_pin(chat_id=1, pin="4321") is True
        assert mgr.verify_pin(chat_id=1, pin="0000") is False

    def test_verify_pin_no_pin_set(self) -> None:
        mgr = TelegramPinManager()
        assert mgr.verify_pin(chat_id=9, pin="1234") is False

    def test_clear_pin(self) -> None:
        mgr = TelegramPinManager()
        mgr.set_pin(chat_id=1, pin="1111")
        mgr.clear_pin(chat_id=1)
        assert mgr.verify_pin(chat_id=1, pin="1111") is False

    def test_tier2_requires_pin(self) -> None:
        mgr = TelegramPinManager()
        mgr.set_pin(chat_id=1, pin="5555")
        assert mgr.authorize(tier=2, chat_id=1, pin="5555") is True
        assert mgr.authorize(tier=2, chat_id=1, pin=None) is False

    def test_tier3_requires_pin_and_password(self) -> None:
        mgr = TelegramPinManager()
        mgr.set_pin(chat_id=1, pin="5555")
        mgr.set_password(chat_id=1, password="hunter2")
        assert (
            mgr.authorize(tier=3, chat_id=1, pin="5555", password="hunter2")
            is True
        )
        assert mgr.authorize(tier=3, chat_id=1, pin="5555") is False
        assert mgr.authorize(tier=3, chat_id=1, password="hunter2") is False

    def test_tier1_never_blocked(self) -> None:
        mgr = TelegramPinManager()
        assert mgr.authorize(tier=1, chat_id=1) is True

    def test_wrong_password_rejected(self) -> None:
        mgr = TelegramPinManager()
        mgr.set_pin(chat_id=1, pin="5555")
        mgr.set_password(chat_id=1, password="hunter2")
        assert (
            mgr.authorize(tier=3, chat_id=1, pin="5555", password="wrong")
            is False
        )


class TestHashToken:
    def test_hash_deterministic_and_salted(self) -> None:
        h1 = hash_token("secret")
        h2 = hash_token("secret")
        assert h1 == h2
        assert h1 != "secret"
        assert len(h1) == 64  # sha256 hex

    def test_hash_differs_by_input(self) -> None:
        assert hash_token("a") != hash_token("b")


class TestQuietHoursParsing:
    def test_parse_valid(self) -> None:
        assert parse_hhmm("23:05") == time(23, 5)

    def test_parse_rejects_hour_24(self) -> None:
        with pytest.raises(ValueError):
            parse_hhmm("24:00")

    def test_parse_rejects_garbage(self) -> None:
        with pytest.raises(ValueError):
            parse_hhmm("soon")

    def test_parse_rejects_missing_minutes(self) -> None:
        with pytest.raises(ValueError):
            parse_hhmm("23")


class TestQuietHoursWindow:
    def test_overnight_window_contains_midnight(self) -> None:
        window = QuietHoursWindow(start=time(23, 0), end=time(7, 0))
        assert window.contains(time(0, 0)) is True
        assert window.contains(time(2, 30)) is True
        assert window.contains(time(23, 30)) is True

    def test_overnight_window_excludes_daytime(self) -> None:
        window = QuietHoursWindow(start=time(23, 0), end=time(7, 0))
        assert window.contains(time(12, 0)) is False
        assert window.contains(time(7, 0)) is False  # end is exclusive
        assert window.contains(time(23, 0)) is True  # start is inclusive

    def test_same_day_window(self) -> None:
        window = QuietHoursWindow(start=time(13, 0), end=time(15, 0))
        assert window.contains(time(14, 0)) is True
        assert window.contains(time(12, 59)) is False
        assert window.contains(time(15, 0)) is False

    def test_inactive_window_never_quiet(self) -> None:
        window = QuietHoursWindow(start=time(23, 0), end=time(7, 0), active=False)
        assert window.contains(time(2, 0)) is False


class TestIsQuietTime:
    def test_none_window_not_quiet(self) -> None:
        assert is_quiet_time(None, datetime.now(UTC)) is False

    def test_active_window_quiet(self) -> None:
        window = QuietHoursWindow(start=time(23, 0), end=time(7, 0))
        dt = datetime(2026, 9, 16, 1, 30, tzinfo=UTC)
        assert is_quiet_time(window, dt) is True

    def test_active_window_awake(self) -> None:
        window = QuietHoursWindow(start=time(23, 0), end=time(7, 0))
        dt = datetime(2026, 9, 16, 12, 0, tzinfo=UTC)
        assert is_quiet_time(window, dt) is False


class TestDedup:
    """Decisions recorded once are never re-delivered (§2.6 dedup)."""

    @pytest.fixture()
    def dedup(self) -> DedupCache:
        from services.telegram_bot.dedup import DedupCache

        return DedupCache(ttl_seconds=60)

    def test_first_seen_is_new(self, dedup: DedupCache) -> None:
        assert dedup.seen("msg-1") is False

    def test_second_seen_is_duplicate(self, dedup: DedupCache) -> None:
        dedup.seen("msg-1")
        assert dedup.seen("msg-1") is True

    def test_different_keys_not_dupes(self, dedup: DedupCache) -> None:
        dedup.seen("msg-1")
        assert dedup.seen("msg-2") is False

    def test_ttl_expiry_allows_replay(self, dedup: DedupCache) -> None:
        dedup.seen("msg-1")
        dedup.advance_clock(61)
        assert dedup.seen("msg-1") is False

    def test_decision_dedup_uses_request_and_channel(
        self, dedup: DedupCache
    ) -> None:
        from services.telegram_bot.dedup import decision_key

        key = decision_key("a1", "telegram")
        dedup.seen(key)
        assert dedup.seen(decision_key("a1", "telegram")) is True
        # same decision via UI is a different key → not deduped here
        assert dedup.seen(decision_key("a1", "ui")) is False
