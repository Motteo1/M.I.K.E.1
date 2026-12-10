"""Internal HMAC-verified endpoints for first-party services (P6-T01).

``POST /internal/approvals/decide`` — the Telegram decision bridge resolves
an approval on behalf of the Principal's account:

- Auth: ``Authorization: Bearer <HMAC service token>`` minted for
  sender=telegram-bot / audience=api-gateway (the same minter convention as
  the docker-proxy and knowledge-bank internal routes).
- The Telegram ``chat_id`` is resolved to a user via
  ``user.telegram_chat_id``; unknown chats are refused (403) — a chat id
  alone never authorizes a decision.
- On success the row is stamped with ``approver`` (the resolved user),
  ``approver_channel="telegram"`` and audited with ``channel`` metadata.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel

from mike_common.db import Base

if TYPE_CHECKING:
    from sqlalchemy.orm import Session


router = APIRouter(prefix="/internal", tags=["internal"])


class InternalDecisionBody(BaseModel):
    chat_id: int
    request_id: str
    action: Literal["approve", "reject"]
    comment: str | None = None
    # §4.2 Telegram factors: Tier 2 re-enters the PIN; Tier 3 adds the
    # account password. They are verified here and never stored or logged.
    pin: str | None = None
    password: str | None = None


_state: dict[str, Any] = {"minter": None, "session_factory": None}


def configure_internal(
    *,
    minter: Any = None,
    session_factory: Any = None,
) -> None:
    """Wire the HMAC verifier + DB factory (called from create_app)."""
    if minter is not None:
        _state["minter"] = minter
    if session_factory is not None:
        _state["session_factory"] = session_factory


def _load_minter() -> Any:
    """Return the configured HMAC minter (test seam; monkeypatchable)."""
    return _state["minter"]


def _verify_service_token(
    authorization: str | None,
) -> None:
    minter = _load_minter()
    if minter is None or not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing service token")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        minter.verify(token, "telegram-bot", "api-gateway")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service token") from exc


def _audit(session: Session, **kw: Any) -> None:
    from .approvals import _audit as approvals_audit

    approvals_audit(session, **kw)


def _resolve_user(session: Session, chat_id: int) -> Any:
    user_table = Base.metadata.tables["user"]
    row = session.execute(
        user_table.select().where(user_table.c.telegram_chat_id == chat_id)
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unknown Telegram chat — no bound user account",
        )
    return row


def _enforce_tier(row: Any, user_row: Any, body: InternalDecisionBody) -> dict[str, bool]:
    """§4.2: Tier 2 needs the Telegram PIN; Tier 3 needs PIN and password.

    A rejection is always allowed: declining an action cannot cause harm.
    The error detail is a stable code the bot maps to its next prompt.
    """
    from mike_common.security.passwords import verify_password
    from services.telegram_bot.security import hash_token

    if body.action != "approve":
        return {}
    tier = int(row.tier or 0)
    if tier < 2:
        return {}
    expected = getattr(user_row, "telegram_pin_hash", None)
    pin = (body.pin or "").strip()
    if not pin:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="pin_required")
    if expected is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="pin_not_set")
    if not hmac_compare(expected, hash_token(pin, salt=str(user_row.id))):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="pin_invalid")
    factors = {"pin": True}
    if tier >= 3:
        password = body.password or ""
        if not password:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="password_required"
            )
        if not verify_password(password, user_row.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="password_invalid"
            )
        factors["password"] = True
    return factors


def hmac_compare(expected: str, actual: str) -> bool:
    import hmac

    return hmac.compare_digest(expected, actual)


def _stamp_and_audit(
    session: Session,
    *,
    row: Any,
    action: str,
    user_row: Any,
    comment: str | None,
    factors: dict[str, bool] | None = None,
) -> dict[str, str]:
    table = Base.metadata.tables["approval_request"]
    now = datetime.now(UTC)
    new_status = "approved" if action == "approve" else "rejected"

    # Expiry is terminal on every channel: a stale Telegram prompt must not
    # approve an action whose TTL elapsed.
    expires_at = getattr(row, "expires_at", None)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            session.execute(
                table.update()
                .where(table.c.id == row.id)
                .where(table.c.status == "pending")
                .values(status="expired", resolved_at=now)
            )
            _audit(
                session,
                actor=str(user_row.id),
                action=f"approval.{action}",
                target=str(row.id),
                result="denied",
                metadata={"channel": "telegram", "reason": "approval expired"},
            )
            raise HTTPException(
                status_code=status.HTTP_410_GONE, detail="Approval expired"
            )

    # Atomic compare-and-set: a concurrent UI/Telegram decision must lose.
    updated: Any = session.execute(
        table.update()
        .where(table.c.id == row.id)
        .where(table.c.status == "pending")
        .values(
            status=new_status,
            approver=user_row.id,
            approver_channel="telegram",
            approval_comment=comment,
            resolved_at=now,
        )
    )
    if updated.rowcount != 1:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval was already decided",
        )
    _audit(
        session,
        actor=str(user_row.id),
        action=f"approval.{action}",
        target=str(row.id),
        result="success",
        metadata={
            "channel": "telegram",
            "chat_id": user_row.telegram_chat_id,
            "tier": int(row.tier or 0),
            "factors": factors or {},
        },
        commit=False,
    )
    session.commit()
    return {"status": new_status, "approval_id": str(row.id)}


@router.post("/approvals/decide")
def internal_decide(
    body: InternalDecisionBody,
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    """Resolve an approval from the Telegram channel (HMAC-verified)."""
    _verify_service_token(authorization)
    factory = _state["session_factory"]
    if factory is None:
        raise HTTPException(status_code=500, detail="Session factory not configured")
    session: Session = factory()
    try:
        table = Base.metadata.tables["approval_request"]
        try:
            rid = uuid.UUID(body.request_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid request id") from exc
        row = session.execute(table.select().where(table.c.id == rid)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Approval not found")
        if row.status != "pending":
            raise HTTPException(status_code=400, detail=f"Cannot decide: status={row.status}")
        user_row = _resolve_user(session, body.chat_id)
        factors = _enforce_tier(row, user_row, body)
        return _stamp_and_audit(
            session,
            row=row,
            action=body.action,
            user_row=user_row,
            comment=body.comment,
            factors=factors,
        )
    finally:
        session.close()


__all__ = ["InternalDecisionBody", "configure_internal", "router"]
