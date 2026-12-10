"""Telegram command handlers (§4.2 auth matrix).

The service speaks to python-telegram-bot through the ``Messenger``
protocol; the gateway bridge is injected so the bot never reaches into the
database directly. Inline buttons carry ``approve:<id>`` / ``reject:<id>``
as callback data, separate from their label.
"""

from __future__ import annotations

import contextlib
import inspect
import re
from typing import TYPE_CHECKING, Any, Protocol

from services.telegram_bot.dedup import decision_key
from services.telegram_bot.quiet_hours import parse_hhmm

if TYPE_CHECKING:
    from collections.abc import Callable

    from services.telegram_bot.security import TelegramPinManager

# ── boundaries ───────────────────────────────────────────────────────────


class Messenger(Protocol):
    async def send_message(
        self,
        chat_id: int,
        text: str,
        keyboard: list[list[tuple[str, str]]] | None = None,
    ) -> None: ...


class CommandError(Exception):
    """Raised when a command fails validation or authorization."""


class UpdateLike(Protocol):
    @property
    def effective_chat_id(self) -> int: ...


# ── inline keyboard ──────────────────────────────────────────────────────

APPROVE = "approve"
REJECT = "reject"


def build_inline_keyboard(
    request_id: str, tier: int = 1
) -> list[list[tuple[str, str]]]:
    """§4.2: Tier 1 = /approve + inline btn (single tap).

    Each cell is ``(label, callback_data)``; the Bot API must receive the
    data, never the label.
    """
    _ = tier
    return [
        [
            (f"✅ Approve {request_id}", f"{APPROVE}:{request_id}"),
            (f"❌ Reject {request_id}", f"{REJECT}:{request_id}"),
        ]
    ]


# ── handlers ─────────────────────────────────────────────────────────────


class TelegramHandlers:
    COMMANDS = (
        "start",
        "help",
        "status",
        "approvals",
        "approve",
        "reject",
        "quiet",
        "pin",
        "unlink",
        "link",
    )

    def __init__(
        self,
        *,
        messenger: Messenger,
        authorizer: TelegramPinManager,
        status_fn: Callable[[], Any] | None = None,
        list_pending_fn: Callable[[], Any] | None = None,
        approve_fn: Callable[[str, int, int], Any] | None = None,
        reject_fn: Callable[[str, int, str], Any] | None = None,
        set_pin_fn: Callable[[int, str], Any] | None = None,
        quiet_fn: Callable[[int, str | None, str | None], Any] | None = None,
        unlink_fn: Callable[[int], Any] | None = None,
        link_fn: Callable[[int, str], Any] | None = None,
        secure_approve_fn: Callable[[str, int, int, str, str | None], Any] | None = None,
    ) -> None:
        self.messenger = messenger
        self.authorizer = authorizer
        self.status_fn = status_fn
        self.list_pending_fn = list_pending_fn
        self.approve_fn = approve_fn
        self.reject_fn = reject_fn
        self.set_pin_fn = set_pin_fn
        self.quiet_fn = quiet_fn
        self.unlink_fn = unlink_fn
        self.link_fn = link_fn
        self.secure_approve_fn = secure_approve_fn
        self.linked_chat_ids: set[int] = set()
        # Decision dedup cache — attached by the bot wiring (DedupCache or None).
        self.dedup: Any = None
        # Tiers asked for a PIN / password, keyed by chat id.
        self.challenges: dict[int, dict[str, Any]] = {}
        # bookkeeping for tests / diagnostics
        self.set_pin_fn_calls: list[tuple[int, str]] = []
        self.quiet_calls: list[tuple[int, str | None, str | None]] = []
        self.unlink_calls: list[int] = []

    # ── dispatch ─────────────────────────────────────────────────────

    def get_dispatcher(self) -> dict[str, Callable[..., Any]]:
        return {
            "start": self.cmd_start,
            "help": self.cmd_help,
            "status": self.cmd_status,
            "approvals": self.cmd_approvals,
            "approve": self.cmd_approve,
            "reject": self.cmd_reject,
            "quiet": self.cmd_quiet,
            "pin": self.cmd_pin,
            "unlink": self.cmd_unlink,
            "link": self.cmd_link,
        }

    async def _send(self, chat_id: int, text: str) -> None:
        await self.messenger.send_message(chat_id, text)

    async def _call(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Call a bridge seam that may be sync (tests) or async (gateway)."""
        result = fn(*args)
        if inspect.isawaitable(result):
            return await result
        return result

    @staticmethod
    def _detail(exc: Exception) -> str:
        return str(getattr(exc, "detail", "") or exc)

    async def _reply(self, update: Any, chat_id: int, text: str) -> None:
        """Edit the tapped message when possible; otherwise send a new one."""
        query = getattr(update, "callback_query", None)
        edit = getattr(query, "edit_message_text", None)
        if callable(edit):
            try:
                await edit(text)
                return
            except Exception:
                pass
        await self._send(chat_id, text)

    # ── 1. /start ────────────────────────────────────────────────────

    async def cmd_start(self, update: UpdateLike, _context: Any) -> None:
        chat_id = update.effective_chat_id
        linked = chat_id in self.linked_chat_ids
        if self.status_fn is not None:
            try:
                data = await self._call(self.status_fn)
                if isinstance(data, dict) and "linked" in data:
                    linked = bool(data["linked"])
            except Exception:
                pass
        if linked:
            await self._send(
                chat_id,
                "This Telegram account is linked to your M.I.K.E. user. "
                "Use /help to see available commands.",
            )
        else:
            await self._send(
                chat_id,
                "Welcome to M.I.K.E. — this account is not linked yet. "
                "Open Settings in the UI, create a link code, then send "
                "/link <code> here.",
            )

    # ── 2. /help ─────────────────────────────────────────────────────

    async def cmd_help(self, update: UpdateLike, _context: Any) -> None:
        chat_id = update.effective_chat_id
        await self._send(
            chat_id,
            "Available commands:\n"
            "/start — link status\n"
            "/help — this message\n"
            "/status — system summary\n"
            "/approvals — list pending approvals\n"
            "/approve <id> — approve a request\n"
            "/reject <id> [reason] — reject a request\n"
            "/quiet <HH:MM> <HH:MM> | off — quiet hours\n"
            "/pin <4 digits> — set Telegram PIN (Tier 2/3)\n"
            "/link <code> — link this account\n"
            "/unlink — unbind this account",
        )

    # ── 3. /status ───────────────────────────────────────────────────

    async def cmd_status(self, update: UpdateLike, _context: Any) -> None:
        chat_id = update.effective_chat_id
        if self.status_fn is None:
            await self._send(chat_id, "Status data source unavailable.")
            return
        try:
            data = await self._call(self.status_fn)
        except Exception as exc:
            await self._send(chat_id, f"Status unavailable: {self._detail(exc)}")
            return
        if not isinstance(data, dict):
            await self._send(chat_id, "Status data source unavailable.")
            return
        lines: list[str] = []
        for key, value in data.items():
            if key == "linked":
                continue
            if key == "quiet_hours":
                if value:
                    lines.append(f"Quiet hours: {value['start']} → {value['end']}")
                continue
            if key == "pin_set":
                lines.append(f"Telegram PIN set: {'yes' if value else 'no'}")
                continue
            lines.append(f"{key}: {value}")
        await self._send(chat_id, "System status\n" + "\n".join(lines))

    # ── 4. /approvals ────────────────────────────────────────────────

    async def cmd_approvals(self, update: UpdateLike, _context: Any) -> None:
        chat_id = update.effective_chat_id
        if self.list_pending_fn is None:
            await self._send(chat_id, "Approvals data source unavailable.")
            return
        try:
            pending = await self._call(self.list_pending_fn)
        except Exception as exc:
            await self._send(chat_id, f"Approvals unavailable: {self._detail(exc)}")
            return
        if not pending:
            await self._send(chat_id, "No pending approvals.")
            return
        lines = [
            f"[{item['id']}] Tier {item.get('tier', 1)}: {item['summary']}"
            for item in pending[:5]
        ]
        rows: list[list[tuple[str, str]]] = []
        for item in pending[:5]:
            rid = str(item["id"])
            rows.append(
                [
                    ("✅ Approve", f"{APPROVE}:{rid}"),
                    ("❌ Reject", f"{REJECT}:{rid}"),
                ]
            )
        await self.messenger.send_message(
            chat_id,
            f"Pending approvals ({len(pending)}):\n" + "\n".join(lines),
            keyboard=rows,
        )

    # ── 5. /approve ──────────────────────────────────────────────────

    async def cmd_approve(self, update: UpdateLike, context: Any) -> None:
        chat_id = update.effective_chat_id
        if not context.args:
            await self._send(chat_id, "Usage: /approve <request-id>")
            return
        await self._decide(chat_id, context.args[0], APPROVE)

    # ── 6. /reject ───────────────────────────────────────────────────

    async def cmd_reject(self, update: UpdateLike, context: Any) -> None:
        chat_id = update.effective_chat_id
        if not context.args:
            await self._send(chat_id, "Usage: /reject <request-id> [reason]")
            return
        request_id = context.args[0]
        reason = " ".join(context.args[1:])
        if self.reject_fn is None:
            await self._send(chat_id, "Approvals bridge unavailable.")
            return
        try:
            await self._call(self.reject_fn, request_id, chat_id, reason)
        except KeyError:
            await self._send(chat_id, f"Request {request_id} not found.")
            return
        except Exception as exc:
            await self._send(chat_id, self._detail(exc))
            return
        await self._send(
            chat_id,
            f"Request {request_id} rejected."
            + (f" Reason: {reason}" if reason else ""),
        )

    # ── 7. /quiet ────────────────────────────────────────────────────

    async def cmd_quiet(self, update: UpdateLike, context: Any) -> None:
        chat_id = update.effective_chat_id
        args = list(context.args)
        if args and args[0].lower() == "off":
            if self.quiet_fn is not None:
                try:
                    await self._call(self.quiet_fn, chat_id, None, None)
                except Exception as exc:
                    await self._send(chat_id, self._detail(exc))
                    return
            self.quiet_calls.append((chat_id, None, None))
            await self._send(chat_id, "Quiet hours disabled.")
            return
        if len(args) != 2:
            await self._send(
                chat_id, "Usage: /quiet <HH:MM> <HH:MM> (or /quiet off)"
            )
            return
        try:
            parse_hhmm(args[0])
            parse_hhmm(args[1])
        except ValueError:
            await self._send(
                chat_id, "Invalid time format — use HH:MM (24h), e.g. 23:00."
            )
            return
        if self.quiet_fn is not None:
            try:
                await self._call(self.quiet_fn, chat_id, args[0], args[1])
            except Exception as exc:
                await self._send(chat_id, self._detail(exc))
                return
        self.quiet_calls.append((chat_id, args[0], args[1]))
        await self._send(chat_id, f"Quiet hours set: {args[0]} → {args[1]}.")

    # ── 8. /pin ──────────────────────────────────────────────────────

    async def cmd_pin(self, update: UpdateLike, context: Any) -> None:
        chat_id = update.effective_chat_id
        if not context.args:
            await self._send(chat_id, "Usage: /pin <4 digits>")
            return
        pin = context.args[0]
        if not re.fullmatch(r"\d{4}", pin):
            await self._send(chat_id, "PIN must be exactly 4 digits.")
            return
        if self.set_pin_fn is None:
            await self._send(chat_id, "PIN storage unavailable.")
            return
        try:
            await self._call(self.set_pin_fn, chat_id, pin)
        except Exception as exc:
            await self._send(chat_id, self._detail(exc))
            return
        self.authorizer.set_pin(chat_id=chat_id, pin=pin)
        self.set_pin_fn_calls.append((chat_id, pin))
        # Delete the PIN message from the chat history.
        await self._delete_source(update)
        await self._send(
            chat_id, "Telegram PIN set — required for Tier 2 and Tier 3 approvals."
        )

    # ── 9. /unlink ───────────────────────────────────────────────────

    async def cmd_unlink(self, update: UpdateLike, _context: Any) -> None:
        chat_id = update.effective_chat_id
        self.linked_chat_ids.discard(chat_id)
        self.unlink_calls.append(chat_id)
        if self.unlink_fn is not None:
            try:
                await self._call(self.unlink_fn, chat_id)
            except Exception as exc:
                await self._send(chat_id, self._detail(exc))
                return
        await self._send(
            chat_id, "This Telegram account has been unlinked from M.I.K.E."
        )

    # ── 10. /link ────────────────────────────────────────────────────

    async def cmd_link(self, update: UpdateLike, context: Any) -> None:
        chat_id = update.effective_chat_id
        if not context.args:
            await self._send(
                chat_id,
                "Usage: /link <code>\nCreate the code in Settings → Telegram.",
            )
            return
        if self.link_fn is None:
            await self._send(chat_id, "Link service unavailable.")
            return
        try:
            await self._call(self.link_fn, chat_id, context.args[0].strip())
        except Exception as exc:
            await self._send(chat_id, f"Could not link: {self._detail(exc)}")
            return
        self.linked_chat_ids.add(chat_id)
        await self._delete_source(update)
        await self._send(
            chat_id, "Linked. Use /help to see what I can do here."
        )

    # ── inline callbacks ─────────────────────────────────────────────

    async def on_callback(self, update: UpdateLike, _context: Any) -> None:
        """Handle inline-button taps (`approve:<id>` / `reject:<id>`)."""
        chat_id = update.effective_chat_id
        query = getattr(update, "callback_query", None)
        answer = getattr(query, "answer", None)
        if callable(answer):
            with contextlib.suppress(Exception):
                await answer()
        data = getattr(query, "data", "")
        if ":" not in data:
            await self._send(chat_id, "Unknown button.")
            return
        action, request_id = data.split(":", 1)
        if action not in {APPROVE, REJECT}:
            await self._send(chat_id, "Unknown button.")
            return
        try:
            await self._decide(chat_id, request_id, action, update=update)
        except CommandError as exc:
            await self._send(chat_id, str(exc))

    # ── factor replies ───────────────────────────────────────────────

    async def on_text(self, update: UpdateLike, _context: Any) -> None:
        """Consume a PIN or password reply for a pending challenge."""
        chat_id = update.effective_chat_id
        challenge = self.challenges.get(chat_id)
        if challenge is None:
            return
        text = str(getattr(getattr(update, "message", None), "text", "") or "").strip()
        if not text:
            return
        await self._delete_source(update)
        if challenge["step"] == "pin":
            challenge["pin"] = text
            if int(challenge["tier"]) >= 3:
                challenge["step"] = "password"
                await self._send(
                    chat_id,
                    "Now send your account password for this Tier 3 approval.",
                )
                return
            await self._decide(
                chat_id,
                challenge["request_id"],
                challenge["action"],
                pin=text,
            )
            return
        await self._decide(
            chat_id,
            challenge["request_id"],
            challenge["action"],
            pin=challenge.get("pin"),
            password=text,
        )

    async def _delete_source(self, update: Any) -> None:
        message = getattr(update, "message", None)
        message_id = getattr(message, "message_id", None)
        delete = getattr(self.messenger, "delete_message", None)
        if message_id is None or not callable(delete):
            return
        with contextlib.suppress(Exception):
            await delete(update.effective_chat_id, message_id)

    # ── shared decision path with dedup and tier factors ─────────────

    async def _tier_for(self, request_id: str) -> int:
        if self.list_pending_fn is None:
            return 1
        try:
            pending = await self._call(self.list_pending_fn)
        except Exception:
            return 1
        for item in pending:
            if str(item.get("id")) == str(request_id):
                return int(item.get("tier", 1))
        return 1

    async def _decide(
        self,
        chat_id: int,
        request_id: str,
        action: str,
        *,
        pin: str | None = None,
        password: str | None = None,
        update: Any = None,
    ) -> None:
        dedup: Any = self.dedup
        if dedup is not None and dedup.seen(decision_key(request_id, "telegram")):
            await self._send(chat_id, f"Request {request_id} already decided.")
            return
        if action == REJECT:
            if self.reject_fn is None:
                await self._send(chat_id, "Approvals bridge unavailable.")
                return
            try:
                await self._call(self.reject_fn, request_id, chat_id, "")
            except KeyError:
                await self._send(chat_id, f"Request {request_id} not found.")
                return
            except Exception as exc:
                await self._send(chat_id, self._detail(exc))
                return
            self.challenges.pop(chat_id, None)
            await self._reply(update, chat_id, f"Request {request_id} rejected.")
            return

        if self.approve_fn is None and self.secure_approve_fn is None:
            await self._send(chat_id, "Approvals bridge unavailable.")
            return
        tier = await self._tier_for(request_id)
        if tier >= 2 and pin is None:
            self.challenges[chat_id] = {
                "request_id": request_id,
                "action": action,
                "tier": tier,
                "step": "pin",
            }
            await self._send(
                chat_id,
                f"Tier {tier} needs your Telegram PIN. Send it now "
                "(the message is deleted after I read it).",
            )
            return
        if tier >= 3 and password is None:
            self.challenges[chat_id] = {
                "request_id": request_id,
                "action": action,
                "tier": tier,
                "step": "password",
                "pin": pin,
            }
            await self._send(chat_id, "Tier 3 also needs your account password.")
            return

        try:
            if tier >= 2 and self.secure_approve_fn is not None:
                await self._call(
                    self.secure_approve_fn, request_id, chat_id, tier, pin or "", password
                )
            else:
                assert self.approve_fn is not None
                await self._call(self.approve_fn, request_id, chat_id, tier)
        except CommandError:
            raise
        except KeyError:
            await self._send(chat_id, f"Request {request_id} not found.")
            return
        except Exception as exc:
            detail = self._detail(exc)
            if detail == "pin_invalid":
                await self._send(chat_id, "PIN did not match. Try again.")
                return
            if detail == "password_invalid":
                await self._send(chat_id, "Password did not match. Try again.")
                return
            if detail == "pin_not_set":
                await self._send(
                    chat_id, "No Telegram PIN is set. Send /pin <4 digits> first."
                )
                return
            if detail == "unknown_chat":
                await self._send(
                    chat_id, "This chat is not linked. Create a code in Settings."
                )
                return
            await self._send(chat_id, detail)
            return
        self.challenges.pop(chat_id, None)
        await self._reply(update, chat_id, f"Request {request_id} approved.")


__all__ = [
    "APPROVE",
    "REJECT",
    "CommandError",
    "Messenger",
    "TelegramHandlers",
    "build_inline_keyboard",
]
