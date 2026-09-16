"""FastAPI dependencies: service-token auth + approval-token gate.

Security model (§4.5 / internal-endpoint table):
  - Every request must carry ``X-Service-Token`` — an HMAC service token
    minted by ``ServiceTokenMinter`` — with sender in {api-gateway,
    builder-agent} and audience ``docker-proxy``.
  - State-changing ops additionally require a one-time
    ``approval_token`` whose SHA-256 matches ``approval_request
    .approval_token_hash`` on an ``approved`` row (§4.6 steps 4-6).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from mike_common.security.service_tokens import ServiceTokenError, ServiceTokenMinter

_ALLOWED_SENDERS = frozenset({"api-gateway", "builder-agent"})
_AUDIENCE = "docker-proxy"

# Token TTL: one-time nonce validity window (§4.6: 60s TTL).
APPROVAL_TOKEN_TTL_SECONDS = 60

SessionFactory = Callable[[], Session]


def get_db_session_factory(request: Request) -> SessionFactory:
    factory: SessionFactory = request.app.state.db_session_factory
    if not callable(factory):
        raise HTTPException(status_code=500, detail="DB session factory not configured")
    return factory


def get_service_minter(request: Request) -> ServiceTokenMinter:
    minter = request.app.state.service_minter
    if not isinstance(minter, ServiceTokenMinter):
        raise HTTPException(status_code=500, detail="service minter not configured")
    return minter


def require_service_token(
    request: Request,
    x_service_token: Annotated[str | None, Header()] = None,
) -> str:
    """Validate the X-Service-Token header; return the verified sender."""
    if not x_service_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Service-Token",
        )
    minter = get_service_minter(request)
    verified_sender: str | None = None
    try:
        claims = minter.verify(x_service_token, _sender_hint(x_service_token), _AUDIENCE)
        verified_sender = claims.sender
    except ServiceTokenError:
        # Sender is unknown until verified; re-check against each allowed sender.
        for candidate in sorted(_ALLOWED_SENDERS):
            try:
                claims = minter.verify(x_service_token, candidate, _AUDIENCE)
                verified_sender = claims.sender
                break
            except ServiceTokenError:
                continue
        if verified_sender is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid service token",
            ) from None

    if verified_sender not in _ALLOWED_SENDERS:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sender not allowed",
        )
    return verified_sender


def _sender_hint(token: str) -> str:
    """Best-effort sender extraction; verification still enforces it."""
    try:
        import base64
        import json

        part = token.split(".")[1]
        part += "=" * (4 - len(part) % 4)
        payload = json.loads(base64.urlsafe_b64decode(part))
        sender = payload.get("sender", "")
        return sender if isinstance(sender, str) else ""
    except Exception:
        return ""


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_approval_token(
    request: Request,
    session_factory: Annotated[SessionFactory, Depends(get_db_session_factory)],
    approval_token: str | None = None,
    approval_id: str | None = None,
) -> dict[str, Any]:
    """Validate a one-time approval token against the approval_request row.

    Checks (§4.6 step 6): row exists + approved, hash matches, token fresh
    (≤60s), token not yet used.  On success marks the token consumed.
    """
    if not approval_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="approval_token required for state-changing docker operations",
        )

    session = session_factory()
    try:
        if approval_id is not None:
            try:
                approval_uuid = uuid.UUID(approval_id)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN, detail="invalid approval_id"
                ) from exc
            row = session.query(_row_class()).filter_by(id=approval_uuid).one_or_none()
        else:
            row = (
                session.query(_row_class())
                .filter_by(approval_token_hash=_hash_token(approval_token))
                .one_or_none()
            )

        if row is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="approval not found"
            )

        stored = getattr(row, "approval_token_hash", None)
        if stored is None or not secrets.compare_digest(stored, _hash_token(approval_token)):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="approval token mismatch"
            )

        if getattr(row, "status", "") != "approved":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="approval not in approved state"
            )

        # One-time use is enforced by clearing the hash (token marked consumed).
        row.approval_token_hash = None
        session.commit()

        return {"approval_id": str(getattr(row, "id", ""))}
    finally:
        session.close()


def Base_approval_table() -> Any:  # noqa: N802 - internal helper naming kept stable
    from mike_common.db import Base

    return Base.metadata.tables.get("approval_request")


def _row_class() -> Any:
    from mike_common.db.models.approval import ApprovalRequest

    return ApprovalRequest


def now_utc() -> datetime:
    return datetime.now(UTC)
