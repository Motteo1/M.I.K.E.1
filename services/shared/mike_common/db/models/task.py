"""Task management table (ARCHITECTURE.md 2.11, Enhancement 2)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, StringArray


class Task(UUIDPkMixin, TimestampMixin, Base):
    """``task`` — todo/subtask with priority, due date, knowledge links."""

    __tablename__ = "task"
    __table_args__ = (Index("ix_task_user_status_due", "user_id", "status", "due_date"),)

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("task.id"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    project: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tags: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=2)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="todo")
    due_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    linked_knowledge_ids: Mapped[list[uuid.UUID]] = mapped_column(
        StringArray(), nullable=False, default=list
    )
    linked_calendar_event_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("calendar_event.id"), nullable=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


__all__ = ["Task"]
