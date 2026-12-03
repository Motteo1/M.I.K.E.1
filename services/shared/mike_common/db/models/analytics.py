"""Analytics table: usage_metric (ARCHITECTURE.md 2.13, Enhancement 4)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    Double,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, BigSerialPk, JSONText


class UsageMetric(Base):
    """``usage_metric`` — high-write metric rollup (BIGSERIAL surrogate)."""

    __tablename__ = "usage_metric"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "metric_date",
            "metric_name",
            "metric_bucket",
            name="uq_usage_metric_rollup",
        ),
        Index("ix_usage_metric_user_date", "user_id", "metric_date"),
    )

    id: Mapped[int] = mapped_column(BigSerialPk(), primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("user.id"), nullable=False
    )
    metric_date: Mapped[date] = mapped_column(nullable=False)
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_value: Mapped[float] = mapped_column(Double, nullable=False)
    metric_bucket: Mapped[str] = mapped_column(String(16), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONText(), nullable=False, default=dict
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class JournalEntry(UUIDPkMixin, TimestampMixin, Base):
    """``journal_entry`` — one reflection entry per user/period/period-start (P7-T04).

    ``cited_metrics`` keeps the exact counts the markdown cites; ``approval_id``
    links the optional Tier-1 Knowledge Bank save proposal.
    """

    __tablename__ = "journal_entry"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "period", "period_start", name="uq_journal_user_period_start"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    period: Mapped[str] = mapped_column(String(8), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    sentiment: Mapped[str] = mapped_column(String(16), nullable=False)
    cited_metrics: Mapped[str] = mapped_column(Text, nullable=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )


__all__ = ["JournalEntry", "UsageMetric"]
