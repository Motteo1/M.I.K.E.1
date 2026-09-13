"""Approval engine tables: approval_batch, approval_request (ARCHITECTURE.md 2.4).

The approval engine is the single gate for all state-changing actions; every
mutation across the 11 enhancements references an ``approval_request`` row via
``approval_id`` foreign keys.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, UUIDPkMixin
from mike_common.db.types import GUID


class ApprovalBatch(UUIDPkMixin, Base):
    """``approval_batch`` — grouped low-tier approvals (10-min window rule)."""

    __tablename__ = "approval_batch"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("user.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    max_tier: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    size: Mapped[int] = mapped_column(nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ApprovalRequest(UUIDPkMixin, Base):
    """``approval_request`` — one gated action with tier + risk dimensions."""

    __tablename__ = "approval_request"
    __table_args__ = (
        Index("ix_approval_status_tier_created", "status", "tier", "created_at"),
    )

    requester: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("user.id"), nullable=False, index=True
    )
    actor_service: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_batch.id"), nullable=True
    )
    action_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    diff: Mapped[str] = mapped_column(Text, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(8), nullable=False)
    risk_score: Mapped[float] = mapped_column(Double, nullable=False)
    urgency_score: Mapped[float] = mapped_column(Double, nullable=False)
    scope_score: Mapped[float] = mapped_column(Double, nullable=False)
    tier: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tier_reasoning: Mapped[str] = mapped_column(Text, nullable=False)
    tier_floor_applied: Mapped[str | None] = mapped_column(String(64), nullable=True)
    context_profile: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    mfa_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    cooldown_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    approver: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("user.id"), nullable=True
    )
    approver_channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    approval_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_token_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


__all__ = ["ApprovalBatch", "ApprovalRequest"]
