"""Debug/trace table: trace_log (ARCHITECTURE.md 2.17, Enhancement 11)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base
from mike_common.db.types import GUID, BigSerialPk, JSONText


class TraceLog(Base):
    """``trace_log`` — high-volume structured trace/log spans."""

    __tablename__ = "trace_log"
    __table_args__ = (
        Index("ix_trace_log_request", "request_id"),
        Index("ix_trace_log_service_time", "service_name", "start_time"),
    )

    id: Mapped[int] = mapped_column(BigSerialPk(), primary_key=True, autoincrement=True)
    request_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    span_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    parent_span_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    service_name: Mapped[str] = mapped_column(String(64), nullable=False)
    operation: Mapped[str] = mapped_column(String(128), nullable=False)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    level: Mapped[str] = mapped_column(String(8), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(
        JSONText(), nullable=False, default=dict
    )
    stack_trace: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)


__all__ = ["TraceLog"]
