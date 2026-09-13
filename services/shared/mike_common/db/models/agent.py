"""Autonomous agent table: agent_plan (ARCHITECTURE.md 2.16, Enhancement 9)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class AgentPlan(UUIDPkMixin, Base):
    """``agent_plan`` — decomposed goal with checkpointed step execution."""

    __tablename__ = "agent_plan"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    user_goal: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="drafting")
    overall_progress: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0"
    )
    plan_steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    current_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checkpoint_notes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONText(), nullable=False, default=list
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default="now()"
    )


__all__ = ["AgentPlan"]
