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
    approver: str | None = None
    approver_channel: str | None = None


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


class BatchActionRequest(BaseModel):
    """§3.2 batch endpoint body (approve-all / reject-all)."""

    comment: str | None = None
    totp_code: str | None = None  # if any item in the batch is Tier 3
    password: str | None = None  # Tier 2/Tier 3 re-prompt factor
    ui_pin: str | None = None  # §4.2 Tier 2 alternative factor


# ── Helpers ─────────────────────────────────────────────────────────────────


def _get_session_factory(request: Request) -> Any:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise RuntimeError("DB session factory not initialized")
    return factory


TIER_3_COOLDOWN_SECONDS = 300  # §4.2/§4.3: 5 minutes after a Tier 3 decision


def _actor_uuid(actor_sub: str) -> uuid.UUID | None:
    """Parse the JWT ``sub`` claim into a user UUID (None if not a user id)."""
    try:
        return uuid.UUID(actor_sub)
    except (ValueError, AttributeError):
        return None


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


def _verify_tier2_factor(
    session: Any,
    *,
    actor_sub: str,
    password: str | None,
    ui_pin: str | None,
    approval_id: str,
) -> None:
    """§4.2 UI channel, Tier 2: password OR UI PIN (server-validated re-prompt).

    Either supplied factor must verify against the actor's stored
    credentials; the §4.2 matrix is enforced here, not in the client.
    Every refusal is audit-logged (§4.7).
    """
    from sqlalchemy import select

    from mike_common.security.passwords import verify_password, verify_pin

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

    owner = _actor_uuid(actor_sub)
    if owner is None:
        _deny("actor not resolvable")
    user_table = Base.metadata.tables["user"]
    user_row = session.execute(
        select(user_table).where(user_table.c.id == owner)
    ).fetchone()
    if user_row is None:
        _deny("actor not found")

    pin_ok = (
        ui_pin is not None
        and bool(user_row.ui_pin_hash)
        and verify_pin(ui_pin, user_row.ui_pin_hash)
    )
    password_ok = (
        password is not None and verify_password(password, user_row.password_hash)
    )
    if not (pin_ok or password_ok):
        supplied = [name for name, value in (("ui_pin", ui_pin), ("password", password)) if value]
        detail = "tier 2 requires the account password or UI PIN"
        if supplied:
            detail += f" (invalid: {', '.join(supplied)})"
        _deny(detail)


def _as_utc(value: datetime) -> datetime:
    """Normalise a DB timestamp (SQLite returns naive UTC) for comparison."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _is_expired(row: Any, now: datetime | None = None) -> bool:
    """Whether a pending approval has passed its TTL."""
    expires_at = getattr(row, "expires_at", None)
    if expires_at is None:  # Tier 0 rows may never expire
        return False
    return _as_utc(expires_at) <= (now or datetime.now(UTC))


def _mark_expired(
    session: Any,
    table: Any,
    approval_id: uuid.UUID,
    *,
    actor: str,
    action: str,
) -> None:
    """Flip a stale pending row to ``expired`` and audit the refusal."""
    session.execute(
        table.update()
        .where(table.c.id == approval_id)
        .where(table.c.status == "pending")
        .values(status="expired", resolved_at=datetime.now(UTC))
    )
    _audit(
        session,
        actor=actor,
        action=action,
        target=str(approval_id),
        result="denied",
        metadata={"reason": "approval expired"},
    )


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
        approver=str(row.approver) if getattr(row, "approver", None) else None,
        approver_channel=getattr(row, "approver_channel", None),
    )


def _audit(
    session: Any,
    *,
    actor: str,
    action: str,
    target: str,
    result: str,
    metadata: dict[str, Any] | None = None,
    commit: bool = True,
) -> None:
    """Append an immutable audit_log row (§4.7: approval lifecycle is audited).

    ``commit=False`` lets a decision write its row update and audit entry in
    the SAME transaction, so a crash can never leave one without the other.
    """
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
    if commit:
        session.commit()


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.get("", response_model=ApprovalListResponse)
def list_approvals(
    request: Request,
    current_user: Annotated[dict[str, str], Depends(get_current_user)],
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
        owner = _actor_uuid(current_user.get("sub", ""))
        if owner is not None:
            query = query.where(table.c.requester == owner)
        if status_filter:
            query = query.where(table.c.status == status_filter)
        if tier is not None:
            query = query.where(table.c.tier == tier)
        query = query.limit(limit)

        rows = session.execute(query).fetchall()
        # Lazy expiry sweep: a pending row past its TTL is expired, not
        # approvable, and must stop looking actionable in the UI.
        now = datetime.now(UTC)
        stale_ids = [r.id for r in rows if r.status == "pending" and _is_expired(r, now)]
        if stale_ids:
            session.execute(
                table.update()
                .where(table.c.id.in_(stale_ids))
                .where(table.c.status == "pending")
                .values(status="expired", resolved_at=now)
            )
            session.commit()
            rows = session.execute(query).fetchall()
        items = [_row_to_card(r) for r in rows]
        by_tier: dict[int, int] = {}
        for item in items:
            by_tier[item.tier] = by_tier.get(item.tier, 0) + 1
        return ApprovalListResponse(total=len(items), by_tier=by_tier, items=items)
    finally:
        session.close()


@router.get("/{approval_id}", response_model=ApprovalCard)
def get_approval(
    approval_id: str,
    request: Request,
    current_user: Annotated[dict[str, str], Depends(get_current_user)],
) -> ApprovalCard:
    """Get a single approval request by ID (404 for other users' requests)."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("approval_request")
        if table is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval not found")
        row = session.execute(
            table.select().where(table.c.id == uuid.UUID(approval_id))
        ).fetchone()
        if not row or row.requester != _actor_uuid(current_user.get("sub", "")):
            # 404 (not 403) so existence of another user's request never leaks.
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
        if row.requester != _actor_uuid(actor):
            _audit(
                session,
                actor=actor,
                action="approval.approve",
                target=approval_id,
                result="denied",
                metadata={"reason": "not requester"},
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not the requester of this approval")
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

        # Expired approvals are terminal: no factor challenge, no decision.
        if _is_expired(row):
            _mark_expired(
                session,
                table,
                uuid.UUID(approval_id),
                actor=actor,
                action="approval.approve",
            )
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="Approval expired",
            )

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

        # §4.2: Tier 2 (password OR UI PIN) enforced server-side.
        if row.tier == 2:
            _verify_tier2_factor(
                session,
                actor_sub=actor,
                password=body.password,
                ui_pin=body.ui_pin,
                approval_id=approval_id,
            )

        # §4.6 step 4: one-time 32-byte nonce, hashed onto the row, 60s TTL
        # downstream (the Docker Proxy validates + consumes it).
        import hashlib
        import secrets

        raw_token = secrets.token_urlsafe(32)
        # Atomic compare-and-set: the status predicate makes a concurrent
        # second decision lose instead of overwriting the first one.
        updated = session.execute(
            table.update()
            .where(table.c.id == uuid.UUID(approval_id))
            .where(table.c.status == "pending")
            .values(
                status="approved",
                approval_token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                approver=_actor_uuid(actor),
                approver_channel="ui",
                resolved_at=datetime.now(UTC),
            )
        )
        if updated.rowcount != 1:
            session.rollback()
            _audit(
                session,
                actor=actor,
                action="approval.approve",
                target=approval_id,
                result="denied",
                metadata={"reason": "already decided"},
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Approval was already decided",
            )
        _audit(
            session,
            actor=actor,
            action="approval.approve",
            target=approval_id,
            result="success",
            metadata={"channel": "ui"},
            commit=False,
        )
        session.commit()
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
        if row.requester != _actor_uuid(actor):
            _audit(
                session,
                actor=actor,
                action="approval.reject",
                target=approval_id,
                result="denied",
                metadata={"reason": "not requester"},
            )
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not the requester of this approval")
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

        if _is_expired(row):
            _mark_expired(
                session,
                table,
                uuid.UUID(approval_id),
                actor=actor,
                action="approval.reject",
            )
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail="Approval expired",
            )

        updated = session.execute(
            table.update()
            .where(table.c.id == uuid.UUID(approval_id))
            .where(table.c.status == "pending")
            .values(
                status="rejected",
                approver=_actor_uuid(actor),
                approver_channel="ui",
                resolved_at=datetime.now(UTC),
            )
        )
        if updated.rowcount != 1:
            session.rollback()
            _audit(
                session,
                actor=actor,
                action="approval.reject",
                target=approval_id,
                result="denied",
                metadata={"reason": "already decided"},
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Approval was already decided",
            )
        _audit(
            session,
            actor=actor,
            action="approval.reject",
            target=approval_id,
            result="success",
            metadata={"channel": "ui"},
            commit=False,
        )
        session.commit()
        return {"status": "rejected", "approval_id": approval_id}
    finally:
        session.close()


# ── §3.2 batch endpoints (/api/v1/batches/{id}/approve-all|reject-all) ─────


batch_router = APIRouter(
    prefix="/api/v1/batches",
    tags=["approvals"],
    dependencies=[Depends(get_current_user)],
)


def _batch_action(
    batch_id: str,
    request: Request,
    current_user: dict[str, str],
    body: BatchActionRequest,
    *,
    new_status: str,
) -> dict[str, Any]:
    """§4.3: batch approve = all items approve; batch reject = all reject.

    Only *pending* items are acted on (already-resolved decisions are left
    untouched).  The strongest tier present decides the §4.2 factor
    challenge, verified once BEFORE any update so a multi-Tier-3 batch
    cannot trip its own cooldown mid-way.
    """
    action = f"approval.batch_{new_status}"
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("approval_request")
        if table is None:
            raise HTTPException(status_code=500, detail="Table not found")
        try:
            bid = uuid.UUID(batch_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Batch not found") from exc
        rows = session.execute(table.select().where(table.c.batch_id == bid)).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="Batch not found")

        actor = current_user.get("sub", "unknown")
        owner = _actor_uuid(actor)
        if owner is None or any(r.requester != owner for r in rows):
            _audit(
                session,
                actor=actor,
                action=action,
                target=batch_id,
                result="denied",
                metadata={"reason": "not requester"},
            )
            raise HTTPException(status_code=403, detail="Not the requester of this batch")

        now = datetime.now(UTC)
        stale = [r for r in rows if r.status == "pending" and _is_expired(r, now)]
        for row in stale:
            session.execute(
                table.update()
                .where(table.c.id == row.id)
                .where(table.c.status == "pending")
                .values(status="expired", resolved_at=now)
            )
        pending = [r for r in rows if r.status == "pending" and not _is_expired(r, now)]
        if pending:
            max_tier = max(r.tier for r in pending)
            if max_tier >= 3:
                _verify_tier3_credentials(
                    session,
                    actor_sub=actor,
                    row=pending[0],
                    totp_code=body.totp_code,
                    password=body.password,
                    approval_id=str(pending[0].id),
                )
            elif max_tier == 2:
                _verify_tier2_factor(
                    session,
                    actor_sub=actor,
                    password=body.password,
                    ui_pin=body.ui_pin,
                    approval_id=str(bid),
                )

        changed: list[str] = []
        for row in pending:
            values: dict[str, Any] = {
                "status": new_status,
                "resolved_at": datetime.now(UTC),
                "approver": _actor_uuid(actor),
                "approver_channel": "ui",
            }
            if new_status == "approved":
                import hashlib
                import secrets

                raw_token = secrets.token_urlsafe(32)
                values["approval_token_hash"] = hashlib.sha256(raw_token.encode()).hexdigest()
            updated = session.execute(
                table.update()
                .where(table.c.id == row.id)
                .where(table.c.status == "pending")
                .values(**values)
            )
            if updated.rowcount == 1:
                changed.append(str(row.id))

        # Once nothing is pending, the batch itself resolves (§2.4 lifecycle).
        still_pending = session.execute(
            table.select().where(table.c.batch_id == bid).where(table.c.status == "pending")
        ).fetchall()
        if not still_pending:
            batch_table = Base.metadata.tables["approval_batch"]
            session.execute(
                batch_table.update()
                .where(batch_table.c.id == bid)
                .values(status=new_status, resolved_at=datetime.now(UTC))
            )
        session.commit()
        _audit(
            session,
            actor=actor,
            action=action,
            target=batch_id,
            result="success",
            metadata={new_status: len(changed), "expired": len(stale)},
        )
        result: dict[str, Any] = {
            "batch_id": batch_id,
            "status": new_status,
            new_status: len(changed),
            "items": changed,
        }
        if stale:
            result["expired"] = len(stale)
        return result
    finally:
        session.close()


@batch_router.post("/{batch_id}/approve-all")
def batch_approve_all(
    batch_id: str,
    body: BatchActionRequest,
    request: Request,
    current_user: Annotated[dict[str, str], Depends(get_current_user)],
) -> dict[str, Any]:
    """§3.2: approve every pending request in the batch."""
    return _batch_action(batch_id, request, current_user, body, new_status="approved")


@batch_router.post("/{batch_id}/reject-all")
def batch_reject_all(
    batch_id: str,
    body: BatchActionRequest,
    request: Request,
    current_user: Annotated[dict[str, str], Depends(get_current_user)],
) -> dict[str, Any]:
    """§3.2: reject every pending request in the batch."""
    return _batch_action(batch_id, request, current_user, body, new_status="rejected")
