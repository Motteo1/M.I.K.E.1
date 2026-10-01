"""Telegram bot worker loop (P4-T02, §2.10 / §3.6).

Runs the §4.2 channel-matrix bot as a long-polling process:

  - ``TELEGRAM_BOT_TOKEN`` arrives as a Docker secret (§4.8) or the
    ``MIKE_TELEGRAM_BOT_TOKEN`` env fallback (compose dev mode).
  - The real ``TelegramHandlers`` command surface (9 commands + inline
    callbacks) is registered on the python-telegram-bot application with
    HTTP-loopback fakes for the messenger bridge (§3.6 decision bridge posts
    approvals back to the API GW over the backend network).
  - SIGTERM → ``stop`` cancels the polling loop gracefully (tini forwards
    the signal, P4-T01).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from typing import Any

DEFAULT_INTERVAL_S = 30


def _bot_token() -> str:
    from services.runtime import _secret

    return _secret("telegram_bot_token")


class _LoopbackMessenger:
    """§3.6 bridge stub: sends via the Bot API handle passed at runtime.

    Structurally satisfies the ``Messenger`` protocol: ``send_message`` is
    awaited for its side effect (delivery); the Bot API message object is
    discarded because handlers never consume a return value.
    """

    def __init__(self, bot: Any) -> None:
        self._bot = bot

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: list[list[str]] | None = None,
    ) -> None:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        reply_markup = (
            InlineKeyboardMarkup(
                [[InlineKeyboardButton(text=cell, callback_data=cell) for cell in row] for row in keyboard]
            )
            if keyboard
            else None
        )
        await self._bot.send_message(
            chat_id=chat_id, text=text, reply_markup=reply_markup
        )


def _authorizer() -> Any:
    from services.telegram_bot.security import TelegramPinManager

    # PIN store is database-backed in production (§4.2); the container boots
    # with an empty in-memory store until the API GW decision bridge is live
    # (P4-T07) — TelegramPinManager hashes at rest via hash_token.
    return TelegramPinManager()


def _build_handlers(bot: Any) -> Any:
    from services.telegram_bot.handlers import TelegramHandlers

    return TelegramHandlers(
        messenger=_LoopbackMessenger(bot),
        authorizer=_authorizer(),
    )


def _build_application() -> Any:
    """Build the python-telegram-bot application with the 9 commands wired."""
    from telegram.ext import ApplicationBuilder, CallbackQueryHandler, CommandHandler

    from services.telegram_bot.handlers import TelegramHandlers

    app = ApplicationBuilder().token(_bot_token()).build()
    handlers = _build_handlers(app.bot)
    for name in TelegramHandlers.COMMANDS:
        app.add_handler(CommandHandler(name, getattr(handlers, f"cmd_{name}")))
    app.add_handler(CallbackQueryHandler(handlers.on_callback))
    app.bot_data["handlers"] = handlers  # decision bridge reads this (P4-T07)
    app.bot_data["instance_id"] = str(uuid.uuid4())
    return app


async def _reminder_flush_loop(
    app: Any, stop: asyncio.Event, *, interval_s: int
) -> None:
    """P6-T02: deliver due reminders persisted as telegram outbox rows.

    Rows are tagged ``telegram:<chat_id>`` by the calendar worker's
    ``OutboxReminderQueue``; a failed/failed-to-connect send leaves the row
    pending (defer ≠ fail, §4.9) so delivery retries next cycle.
    """
    from datetime import UTC, datetime

    from services.telegram_bot.reminders_outbox import (
        mark_sent,
        pending_telegram_rows,
    )

    engine: Any = None
    while not stop.is_set():
        try:
            if engine is None:
                from services.runtime import _build_engine

                engine = _build_engine()
            with engine.connect() as conn:
                rows = pending_telegram_rows(conn)
            for row in rows:
                chat_id = str(row.recipient).removeprefix("telegram:")
                try:
                    await app.bot.send_message(int(chat_id), f"{row.subject}\n\n{row.body}")
                except Exception:
                    continue
                with engine.begin() as conn:
                    mark_sent(conn, row.id, datetime.now(UTC))
        except Exception as exc:
            print(f"[telegram-bot] reminder flush error: {exc}", flush=True)
            engine = None
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval_s)


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Long-polling loop; exits gracefully when ``stop`` is set."""
    app = _build_application()
    await app.initialize()
    await app.start()
    updater = getattr(app, "updater", None)
    if updater is not None:
        await updater.start_polling(drop_pending_updates=True)
    flush_task = asyncio.create_task(
        _reminder_flush_loop(app, stop, interval_s=DEFAULT_INTERVAL_S)
    )
    try:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=None)
    finally:
        flush_task.cancel()
        with contextlib.suppress(Exception):
            await flush_task
        if updater is not None:
            with contextlib.suppress(Exception):
                await updater.stop()
        if updater is not None:
            with contextlib.suppress(Exception):
                await updater.stop()
        with contextlib.suppress(Exception):
            await app.stop()
        with contextlib.suppress(Exception):
            await app.shutdown()


__all__ = ["main"]
