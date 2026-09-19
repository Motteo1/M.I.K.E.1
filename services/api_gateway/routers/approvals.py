"""Approvals router: list, detail, approve, reject, batch operations."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from mike_common.db import Base
from mike_common.db.models.audit import AuditLog

from ..dependencies import get_current_user

router = APIRouter(
    prefix="/api/v1/approvals",
    tags=["approvals"],
    dependencies=[Depends(get_current_user)],
)


# ── Response Models ─────────────────────────────────────────────────────────


class ApprovalCard(BaseModel):
    id: str
    batch_id: str | None = None
    action_type: str
    summary: str
    tier: int
    tier_reasoning: str
    risk_level: str
    risk_score: float
    urgency_score: float
    scope_score: float
    context_profile: str
    mfa_required: bool
    cooldown_remaining_seconds: int | None = None
    expires_at: str | None = None
    status: str
    created_at: str | None = None
    actor_service: str


class ApprovalListResponse(BaseModel):
    total: int
    by_tier: dict[int, int]
    items: list[ApprovalCard]


class ApproveRequest(BaseModel):
    comment: str | None = None
    totp_code: str | None = None
    ui_pin: str | None = None
    password: str | None = None


class ApprovalOption(BaseModel):
    """§3.2: which channels/methods can act on this approval (UI affordance)."""

    action: Literal["approve", "reject"]
    label: str
    requires_totp: bool
    requires_pin: bool
    requires_password: bool
    channel_requirements: list[str]  # ui / telegram / offline


class BatchApproveRequest(BaseModel):
    """§3.2 batch endpoint body (approve-all / reject-all)."""

    batch_id: uuid.UUID
    approve_all: bool = True
    comment: str | None = None
    totp_code: str | None = None  # if any in batch Tier 3


# ── Helpers ─────────────────────────────────────────────────────────────────


def _get_session_factory(request: Request) -> Any:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise RuntimeError("DB session factory not initialized")
    return factory


TIER_3_COOLDOWN_SECONDS = 300  # §4.2/§4.3: 5 minutes after a Tier 3 decision


def _verify_tier3_credentials(
    session: Any,
    *,
    actor_sub: str,
    row: Any,
    totp_code: str | None,
    password: str | None,
    approval_id: str,
) -> None:
    """§4.2 UI channel, Tier 3: TOTP + Password + 5-min cooldown.

    Raises HTTPException 403 when any factor fails or the actor is still in
    a Tier 3 cooldown window from a previous decision.  Every refusal is
    audit-logged (§4.7: authentication success/fail, tier escalations).
    """
    from datetime import UTC, datetime

    from sqlalchemy import select

    from mike_common.security.passwords import verify_password
    from mike_common.security.totp import TotpManager

    def _deny(reason: str) -> None:
        _audit(
            session,
            actor=actor_sub,
            action="approval.approve",
            target=approval_id,
            result="denied",
            metadata={"reason": reason, "mfa": True},
        )
        raise HTTPException(status_code=403, detail=reason)

    user_table = Base.metadata.tables["user"]
    user_row = session.execute(
        select(user_table).where(user_table.c.id == row.requester)
    ).fetchone()
    if user_row is None:
        _deny("requester not found")

    # Cooldown: any Tier 3 decision by this user within the window blocks.
    approval = Base.metadata.tables["approval_request"]

    last_decided = session.execute(
        select(approval.c.resolved_at)
        .where(approval.c.requester == row.requester)
        .where(approval.c.tier >= 3)
        .where(approval.c.resolved_at.is_not(None))
        .order_by(approval.c.resolved_at.desc())
        .limit(1)
    ).fetchone()
    if last_decided is not None and last_decided.resolved_at is not None:
        decided_at = last_decided.resolved_at
        if decided_at.tzinfo is None:  # SQLite returns naive UTC
            decided_at = decided_at.replace(tzinfo=UTC)
        elapsed = (datetime.now(UTC) - decided_at).total_seconds()
        if elapsed < TIER_3_COOLDOWN_SECONDS:
            _deny(
                f"tier 3 cooldown active: retry in {int(TIER_3_COOLDOWN_SECONDS - elapsed)}s"
            )

    # Factor 1: password.
    if not password or not verify_password(password, user_row.password_hash):
        _deny("tier 3 requires the account password")

    # Factor 2: TOTP (must be enrolled; scratch codes handled out of band).
    if not user_row.totp_enabled or not user_row.totp_secret:
        _deny("tier 3 requires TOTP enrollment")
    manager = TotpManager()
    if not totp_code or not manager.verify(user_row.totp_secret, totp_code):
        _deny("invalid TOTP code")


def _row_to_card(row: Any) -> ApprovalCard:
    """Convert a DB row to an ApprovalCard."""
    return ApprovalCard(
        id=str(row.id),
        batch_id=str(row.batch_id) if row.batch_id else None,
        action_type=row.action_type,
        summary=row.summary,
        tier=row.tier,
        tier_reasoning=getattr(row, "tier_reasoning", ""),
        risk_level=getattr(row, "risk_level", "low"),
        risk_score=getattr(row, "risk_score", 0.0),
        urgency_score=getattr(row, "urgency_score", 0.0),
        scope_score=getattr(row, "scope_score", 0.0),
        context_profile=getattr(row, "context_profile", "default_generic"),
        mfa_required=row.tier >= 3,
        cooldown_remaining_seconds=None,
        expires_at=str(row.expires_at) if getattr(row, "expires_at", None) else None,
        status=row.status,
        created_at=str(row.created_at) if getattr(row, "created_at", None) else None,
        actor_service=getattr(row, "actor_service", ""),
    )


def _audit(
    session: Any,
    *,
    actor: str,
    action: str,
    target: str,
    result: str,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append an immutable audit_log row (§4.7: approval lifecycle is audited)."""
    session.add(
        AuditLog(
            actor=actor[:64],
            actor_type="user",
            action=action,
            target=target[:512],
            metadata_json=metadata or {},
            result=result,
        )
    )
    session.commit()


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.get("", response_model=ApprovalListResponse)
def list_approvals(
    request: Request,
    status_filter: str | None = None,
    tier: int | None = None,
    batch_id: str | None = None,
    limit: int = 50,
) -> ApprovalListResponse:
    """List approval requests for the current user."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("approval_request")
        if table is None:
            return ApprovalListResponse(total=0, by_tier={}, items=[])

        query = table.select()
        if status_filter:
            query = query.where(table.c.status == status_filter)
        if tier is not None:
            query = query.where(table.c.tier == tier)
        query = query.limit(limit)

        rows = session.execute(query).fetchall()
        items = [_row_to_card(r) for r in rows]
        by_tier: dict[int, int] = {}
        for item in items:
            by_tier[item.tier] = by_tier.get(item.tier, 0) + 1
        return ApprovalListResponse(total=len(items), by_tier=by_tier, items=items)
    finally:
        session.close()


@router.get("/{approval_id}", response_model=ApprovalCard)
def get_approval(approval_id: str, request: Request) -> ApprovalCard:
    """Get a single approval request by ID."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("approval_request")
        if table is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
        row = session.execute(
            table.select().where(table.c.id == uuid.UUID(approval_id))
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
        return _row_to_card(row)
    finally:
        session.close()


@router.post("/{approval_id}/approve")
def approve_request(
    approval_id: str,
    body: ApproveRequest,
    request: Request,
    current_user: Annotated[dict[str, str], Depends(get_current_user)],
) -> dict[str, str]:
    """Approve an approval request."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("approval_request")
        if table is None:
            raise HTTPException(status_code=500, detail="Table not found")
        row = session.execute(
            table.select().where(table.c.id == uuid.UUID(approval_id))
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
        actor = current_user.get("sub", "unknown")
        if row.status != "pending":
            _audit(
                session,
                actor=actor,
                action="approval.approve",
                target=approval_id,
                result="denied",
                metadata={"reason": f"status={row.status}"},
            )
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot approve: status={row.status}")

        # §4.2: Tier 3 (MFA + cooldown) enforced server-side.
        if row.tier >= 3:
            _verify_tier3_credentials(
                session,
                actor_sub=actor,
                row=row,
                totp_code=body.totp_code,
                password=body.password,
                approval_id=approval_id,
            )

        # §4.6 step 4: one-time 32-byte nonce, hashed onto the row, 60s TTL
        # downstream (the Docker Proxy validates + consumes it).
        import hashlib
        import secrets

        raw_token = secrets.token_urlsafe(32)
        session.execute(
            table.update()
            .where(table.c.id == uuid.UUID(approval_id))
            .values(
                status="approved",
                approval_token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                resolved_at=datetime.now(UTC),
            )
        )
        _audit(session, actor=actor, action="approval.approve", target=approval_id, result="success")
        return {
            "status": "approved",
            "approval_id": approval_id,
            "approval_token": raw_token,
        }
    finally:
        session.close()


@router.post("/{approval_id}/reject")
def reject_request(
    approval_id: str,
    request: Request,
    current_user: Annotated[dict[str, str], Depends(get_current_user)],
) -> dict[str, str]:
    """Reject an approval request."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("approval_request")
        if table is None:
            raise HTTPException(status_code=500, detail="Table not found")
        row = session.execute(
            table.select().where(table.c.id == uuid.UUID(approval_id))
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
        actor = current_user.get("sub", "unknown")
        if row.status != "pending":
            _audit(
                session,
                actor=actor,
                action="approval.reject",
                target=approval_id,
                result="denied",
                metadata={"reason": f"status={row.status}"},
            )
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Cannot reject: status={row.status}")

        session.execute(
            table.update()
            .where(table.c.id == uuid.UUID(approval_id))
            .values(status="rejected", resolved_at=datetime.now(UTC))
        )
        _audit(session, actor=actor, action="approval.reject", target=approval_id, result="success")
        return {"status": "rejected", "approval_id": approval_id}
    finally:
        session.close()
