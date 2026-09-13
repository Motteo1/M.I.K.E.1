"""Analytics table: usage_metric (ARCHITECTURE.md 2.13, Enhancement 4)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import DateTime, Double, ForeignKey, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base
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


__all__ = ["UsageMetric"]
