"""Internal Telegram channel endpoints (§4.2 / §3.6).

The bot container holds only the bot token — no database secret — so every
read and write it needs goes through these HMAC-verified routes. The decide
path stays in ``internal.py`` (one compare-and-set implementation).

Endpoints (sender=telegram-bot, audience=api-gateway):

- ``POST /internal/telegram/link``      redeem a one-time code from Settings
- ``POST /internal/telegram/unlink``    unbind this chat
- ``POST /internal/telegram/pin``       set the Telegram PIN (Tier 2/3)
- ``POST /internal/telegram/quiet``     save or clear quiet hours
- ``GET  /internal/telegram/context``   linked state, quiet hours, counts
- ``GET  /internal/telegram/approvals`` pending approvals for this chat
- ``GET  /internal/telegram/reminders`` pending reminder rows for this chat
- ``POST /internal/telegram/reminders/{row_id}/sent``
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from mike_common.db import Base

from ..dependencies import CurrentUser  # noqa: TC001  (FastAPI resolves this alias at runtime)
from .internal import _verify_service_token

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

router = APIRouter(prefix="/internal/telegram", tags=["internal"])

TELEGRAM_PREFIX = "telegram:"


# ── helpers ─────────────────────────────────────────────────────────────────


def _session(request: Request) -> Session:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="Session factory not configured")
    session: Session = factory()
    return session


def _user_table() -> Any:
    return Base.metadata.tables["user"]


def _user_by_chat(session: Session, chat_id: int) -> Any:
    table = _user_table()
    row = session.execute(
        select(table).where(table.c.telegram_chat_id == chat_id)
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="unknown_chat",
        )
    return row


def _user_by_id(session: Session, user_id: uuid.UUID) -> Any:
    table = _user_table()
    row = session.execute(select(table).where(table.c.id == user_id)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    return row


def code_hash(code: str) -> str:
    """Hash a link code; the plain code never reaches the database."""
    return hashlib.sha256(f"telegram-link:{code.strip().upper()}".encode()).hexdigest()


# ── request bodies ──────────────────────────────────────────────────────────


class LinkBody(BaseModel):
    chat_id: int
    code: str = Field(min_length=4, max_length=32)


class ChatBody(BaseModel):
    chat_id: int


class PinBody(BaseModel):
    chat_id: int
    pin: str = Field(min_length=4, max_length=4, pattern=r"^\d{4}$")


class QuietBody(BaseModel):
    chat_id: int
    start: str | None = None
    end: str | None = None


# ── endpoints ───────────────────────────────────────────────────────────────


@router.post("/link")
def link_chat(
    body: LinkBody,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Redeem a one-time code and bind this chat to the code's owner."""
    _verify_service_token(authorization)
    session = _session(request)
    try:
        table = Base.metadata.tables["telegram_link_code"]
        now = datetime.now(UTC)
        row = session.execute(
            select(table)
            .where(table.c.code_hash == code_hash(body.code))
            .where(table.c.used_at.is_(None))
            .where(table.c.expires_at > now)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=400, detail="code_invalid")
        user_table = _user_table()
        # A chat is bound to exactly one account.
        session.execute(
            user_table.update()
            .where(user_table.c.telegram_chat_id == body.chat_id)
            .where(user_table.c.id != row.user_id)
            .values(telegram_chat_id=None)
        )
        session.execute(
            user_table.update()
            .where(user_table.c.id == row.user_id)
            .values(telegram_chat_id=body.chat_id)
        )
        session.execute(
            table.update().where(table.c.id == row.id).values(used_at=now)
        )
        session.commit()
        return {"linked": True, "user_id": str(row.user_id)}
    finally:
        session.close()


@router.post("/unlink")
def unlink_chat(
    body: ChatBody,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, bool]:
    _verify_service_token(authorization)
    session = _session(request)
    try:
        user = _user_by_chat(session, body.chat_id)
        _user_table_update(session, user.id, telegram_chat_id=None, telegram_pin_hash=None)
        session.commit()
        return {"ok": True}
    finally:
        session.close()


@router.post("/pin")
def set_pin(
    body: PinBody,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, bool]:
    """Store the Telegram PIN as a salted hash on the user row (§4.2)."""
    _verify_service_token(authorization)
    from services.telegram_bot.security import hash_token

    session = _session(request)
    try:
        user = _user_by_chat(session, body.chat_id)
        _user_table_update(
            session,
            user.id,
            telegram_pin_hash=hash_token(body.pin, salt=str(user.id)),
        )
        session.commit()
        return {"ok": True}
    finally:
        session.close()


@router.post("/quiet")
def set_quiet(
    body: QuietBody,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Save or clear quiet hours in the user row (§2.1)."""
    _verify_service_token(authorization)
    from services.telegram_bot.quiet_hours import parse_hhmm

    if (body.start is None) != (body.end is None):
        raise HTTPException(status_code=400, detail="start and end go together")
    start = parse_hhmm(body.start) if body.start else None
    end = parse_hhmm(body.end) if body.end else None
    session = _session(request)
    try:
        user = _user_by_chat(session, body.chat_id)
        _user_table_update(
            session, user.id, quiet_hours_start=start, quiet_hours_end=end
        )
        session.commit()
        return {
            "ok": True,
            "start": body.start,
            "end": body.end,
        }
    finally:
        session.close()


@router.get("/context")
def context(
    request: Request,
    chat_id: int = Query(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _verify_service_token(authorization)
    session = _session(request)
    try:
        user = _user_by_chat(session, chat_id)
        approvals = Base.metadata.tables["approval_request"]
        pending = session.execute(
            select(func.count())
            .select_from(approvals)
            .where(approvals.c.requester == user.id)
            .where(approvals.c.status == "pending")
        ).scalar_one()
        tasks = Base.metadata.tables["task"]
        open_tasks = session.execute(
            select(func.count())
            .select_from(tasks)
            .where(tasks.c.user_id == user.id)
            .where(tasks.c.status.not_in(("done", "cancelled")))
        ).scalar_one()
        quiet = (
            {
                "start": user.quiet_hours_start.strftime("%H:%M"),
                "end": user.quiet_hours_end.strftime("%H:%M"),
            }
            if user.quiet_hours_start and user.quiet_hours_end
            else None
        )
        return {
            "linked": True,
            "user_id": str(user.id),
            "pending": int(pending),
            "open_tasks": int(open_tasks),
            "quiet_hours": quiet,
            "pin_set": user.telegram_pin_hash is not None,
        }
    finally:
        session.close()


@router.get("/approvals")
def pending_approvals(
    request: Request,
    chat_id: int = Query(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _verify_service_token(authorization)
    session = _session(request)
    try:
        user = _user_by_chat(session, chat_id)
        table = Base.metadata.tables["approval_request"]
        rows = session.execute(
            select(table)
            .where(table.c.requester == user.id)
            .where(table.c.status == "pending")
            .order_by(table.c.created_at)
        ).fetchall()
        items = [
            {
                "id": str(row.id),
                "tier": int(row.tier or 0),
                "action_type": row.action_type,
                "summary": row.summary,
                "risk": float(row.risk_score or 0),
                "urgency": float(row.urgency_score or 0),
                "scope": float(row.scope_score or 0),
                "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            }
            for row in rows
        ]
        return {"items": items}
    finally:
        session.close()


@router.get("/reminders")
def pending_reminders(
    request: Request,
    chat_id: int | None = Query(None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Pending reminder rows tagged for Telegram (defer ≠ fail, §4.9)."""
    _verify_service_token(authorization)
    session = _session(request)
    try:
        table = Base.metadata.tables["outbox_message"]
        query = (
            select(table)
            .where(table.c.status == "pending")
            .where(table.c.recipient.like(f"{TELEGRAM_PREFIX}%"))
        )
        if chat_id is not None:
            _user_by_chat(session, chat_id)
            query = query.where(table.c.recipient == f"{TELEGRAM_PREFIX}{chat_id}")
        rows = session.execute(
            query.order_by(table.c.created_at).limit(20)
        ).fetchall()
        return {
            "items": [
                {
                    "id": str(row.id),
                    "chat_id": str(row.recipient).removeprefix(TELEGRAM_PREFIX),
                    "subject": row.subject,
                    "body": row.body,
                    "created_at": row.created_at.isoformat()
                    if row.created_at
                    else None,
                }
                for row in rows
            ]
        }
    finally:
        session.close()


@router.post("/reminders/{row_id}/sent")
def reminder_sent(
    row_id: str,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, bool]:
    _verify_service_token(authorization)
    session = _session(request)
    try:
        table = Base.metadata.tables["outbox_message"]
        try:
            rid = uuid.UUID(row_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid reminder id") from exc
        result = session.execute(
            table.update()
            .where(table.c.id == rid)
            .where(table.c.status == "pending")
            .values(status="sent", sent_at=datetime.now(UTC))
        )
        session.commit()
        if getattr(result, "rowcount", 0) != 1:
            raise HTTPException(status_code=404, detail="Reminder not pending")
        return {"ok": True}
    finally:
        session.close()


def _user_table_update(session: Session, user_id: uuid.UUID, **values: Any) -> None:
    table = _user_table()
    session.execute(table.update().where(table.c.id == user_id).values(**values))


# ── UI-facing link code (JWT, not service token) ────────────────────────────

ui_router = APIRouter(prefix="/auth/telegram", tags=["auth"])

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_TTL_MINUTES = 10


def _new_code() -> str:
    import secrets

    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


@ui_router.post("/link-code")
def create_link_code(request: Request, current_user: CurrentUser) -> dict[str, Any]:
    """Mint a one-time code the user sends to the bot as ``/link <code>``."""
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="Session factory not configured")
    session: Session = factory()
    try:
        try:
            user_id = uuid.UUID(current_user["sub"])
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=403, detail="Unknown principal") from exc
        table = Base.metadata.tables["telegram_link_code"]
        now = datetime.now(UTC)
        expires = now + timedelta(minutes=CODE_TTL_MINUTES)
        # One live code per account: retire earlier unused codes.
        session.execute(
            table.update()
            .where(table.c.user_id == user_id)
            .where(table.c.used_at.is_(None))
            .values(used_at=now)
        )
        code = _new_code()
        session.execute(
            table.insert().values(
                id=uuid.uuid4(),
                user_id=user_id,
                code_hash=code_hash(code),
                expires_at=expires,
            )
        )
        session.commit()
        return {"code": code, "expires_at": expires.isoformat()}
    finally:
        session.close()


@ui_router.get("")
def link_status(request: Request, current_user: CurrentUser) -> dict[str, Any]:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=500, detail="Session factory not configured")
    session: Session = factory()
    try:
        try:
            user = _user_by_id(session, uuid.UUID(current_user["sub"]))
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=403, detail="Unknown principal") from exc
        chat_id = user.telegram_chat_id
        return {
            "linked": chat_id is not None,
            # The chat id itself is not secret, but it is not useful to the UI.
            "chat_id": int(chat_id) if chat_id is not None else None,
            "pin_set": user.telegram_pin_hash is not None,
        }
    finally:
        session.close()


__all__ = ["code_hash", "router", "ui_router"]
