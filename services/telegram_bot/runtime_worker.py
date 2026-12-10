"""Telegram bot worker loop (P4-T02, §2.10 / §3.6).

Runs the §4.2 channel-matrix bot as a long-polling process:

  - ``TELEGRAM_BOT_TOKEN`` arrives as a Docker secret (§4.8) or the
    ``MIKE_TELEGRAM_BOT_TOKEN`` env fallback (compose dev mode).
  - Every read and write goes through the gateway's HMAC internal routes
    (``services/telegram_bot/client.py``); the container holds no database
    secret, so it cannot touch approvals or user rows directly.
  - SIGTERM → ``stop`` cancels the polling loop gracefully (tini forwards
    the signal, P4-T01).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import uuid
from typing import Any

DEFAULT_INTERVAL_S = 30


def _bot_token() -> str:
    from services.runtime import _secret

    return _secret("telegram_bot_token")


def _gateway_client() -> Any:
    from mike_common.security.service_tokens import ServiceTokenMinter
    from services.runtime import _secret
    from services.telegram_bot.client import GatewayClient

    minter = ServiceTokenMinter(secret=_secret("internal_service_hmac_key"))
    base_url = os.environ.get("MIKE_GATEWAY_URL", "http://api-gateway:8000")
    return GatewayClient(base_url=base_url, minter=minter)


class _LoopbackMessenger:
    """Bot API adapter: sends text, inline buttons, and deletes messages."""

    def __init__(self, bot: Any) -> None:
        self._bot = bot

    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: list[list[tuple[str, str]]] | None = None,
    ) -> None:
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        reply_markup = (
            InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(text=label, callback_data=data)
                        for label, data in row
                    ]
                    for row in keyboard
                ]
            )
            if keyboard
            else None
        )
        await self._bot.send_message(
            chat_id=chat_id, text=text, reply_markup=reply_markup
        )

    async def delete_message(self, chat_id: int, message_id: int) -> None:
        await self._bot.delete_message(chat_id=chat_id, message_id=message_id)


def _authorizer() -> Any:
    from services.telegram_bot.security import TelegramPinManager

    return TelegramPinManager()


def _build_handlers(bot: Any, client: Any) -> Any:
    from services.telegram_bot.dedup import DedupCache
    from services.telegram_bot.handlers import TelegramHandlers

    async def approve(request_id: str, chat_id: int, tier: int) -> dict[str, Any]:
        result: dict[str, Any] = await client.decide(
            chat_id=chat_id, request_id=request_id, action="approve"
        )
        return result

    async def secure_approve(
        request_id: str,
        chat_id: int,
        tier: int,
        pin: str,
        password: str | None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = await client.decide(
            chat_id=chat_id,
            request_id=request_id,
            action="approve",
            pin=pin,
            password=password,
        )
        return result

    async def reject(request_id: str, chat_id: int, reason: str) -> dict[str, Any]:
        result: dict[str, Any] = await client.decide(
            chat_id=chat_id,
            request_id=request_id,
            action="reject",
            comment=reason or None,
        )
        return result

    handlers = TelegramHandlers(
        messenger=_LoopbackMessenger(bot),
        authorizer=_authorizer(),
        status_fn=client.context,
        list_pending_fn=client.approvals,
        approve_fn=approve,
        secure_approve_fn=secure_approve,
        reject_fn=reject,
        set_pin_fn=client.set_pin,
        quiet_fn=client.set_quiet,
        unlink_fn=client.unlink,
        link_fn=client.link,
    )
    handlers.dedup = DedupCache()
    return handlers


def _build_application(client: Any) -> Any:
    """Build the python-telegram-bot application with commands wired."""
    from telegram.ext import (
        ApplicationBuilder,
        CallbackQueryHandler,
        CommandHandler,
        MessageHandler,
        filters,
    )

    from services.telegram_bot.handlers import TelegramHandlers

    app = ApplicationBuilder().token(_bot_token()).build()
    handlers = _build_handlers(app.bot, client)
    for name in TelegramHandlers.COMMANDS:
        app.add_handler(CommandHandler(name, getattr(handlers, f"cmd_{name}")))
    app.add_handler(CallbackQueryHandler(handlers.on_callback))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, handlers.on_text)
    )
    app.bot_data["handlers"] = handlers
    app.bot_data["instance_id"] = str(uuid.uuid4())
    return app


async def _reminder_flush_loop(
    app: Any, client: Any, stop: asyncio.Event, *, interval_s: int
) -> None:
    """P6-T02: deliver due reminders from the gateway-owned outbox.

    A failed send leaves the row pending (defer ≠ fail, §4.9), so delivery
    retries next cycle. Quiet hours do not suppress these: reminders are
    actionable notifications (§4.2).
    """
    while not stop.is_set():
        try:
            rows = await client.reminders()
            for row in rows:
                chat_id = row.get("chat_id")
                if chat_id is None:
                    continue
                try:
                    await app.bot.send_message(
                        int(chat_id), f"{row['subject']}\n\n{row['body']}"
                    )
                except Exception:
                    continue
                await client.ack_reminder(str(row["id"]))
        except Exception as exc:
            print(f"[telegram-bot] reminder flush error: {exc}", flush=True)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval_s)


async def main(stop: asyncio.Event, *, interval_s: int = DEFAULT_INTERVAL_S) -> None:
    """Long-polling loop; exits gracefully when ``stop`` is set."""
    interval = int(os.environ.get("MIKE_TELEGRAM_POLL_INTERVAL_S", str(interval_s)))
    client = _gateway_client()
    app = _build_application(client)
    await app.initialize()
    await app.start()
    updater = getattr(app, "updater", None)
    if updater is not None:
        # Keep updates that arrived while the bot was down: a decision may
        # still be valid, and dropping it would silently lose a tap.
        await updater.start_polling(drop_pending_updates=False)
    flush_task = asyncio.create_task(
        _reminder_flush_loop(app, client, stop, interval_s=interval)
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
        with contextlib.suppress(Exception):
            await app.stop()
        with contextlib.suppress(Exception):
            await app.shutdown()


__all__ = ["main"]
