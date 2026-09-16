"""Telegram Bot Service (P2-T10).

9 commands, polling mode, quiet hours, PIN + password tiers, inline
approval buttons, dedup — per ARCHITECTURE.md §4.2 auth matrix.
"""

from services.telegram_bot.dedup import DedupCache, decision_key
from services.telegram_bot.handlers import (
    CommandError,
    TelegramHandlers,
    build_inline_keyboard,
)
from services.telegram_bot.quiet_hours import (
    QuietHoursWindow,
    is_quiet_time,
    parse_hhmm,
)
from services.telegram_bot.security import TelegramPinManager, hash_token

__all__ = [
    "CommandError",
    "DedupCache",
    "QuietHoursWindow",
    "TelegramHandlers",
    "TelegramPinManager",
    "build_inline_keyboard",
    "decision_key",
    "hash_token",
    "is_quiet_time",
    "parse_hhmm",
]
