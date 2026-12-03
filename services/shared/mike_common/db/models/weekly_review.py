"""Weekly review table: ``weekly_review`` (ARCHITECTURE.md §8.8, P7-T08)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class WeeklyReview(UUIDPkMixin, TimestampMixin, Base):
    """One weekly review per user/week (§8.8), updated in place on re-runs."""

    __tablename__ = "weekly_review"
    __table_args__ = (
        UniqueConstraint("user_id", "week_start", name="uq_weekly_review_user_week"),
        Index("ix_weekly_review_user_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    week_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    week_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    stats: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )


__all__ = ["WeeklyReview"]
