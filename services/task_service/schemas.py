"""§3.9 Tasks (Enhancement 2) API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from datetime import datetime  # noqa: TC003 - required at runtime by pydantic

from pydantic import BaseModel, Field

__all__ = ["TaskRequest"]


class TaskRequest(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    project: str | None = Field(default=None, max_length=128)
    tags: list[str] = Field(default_factory=list)
    priority: int = Field(default=2, ge=1, le=4)  # §2.11: 1..4
    due_date: datetime | None = None
    reminder_at: datetime | None = None
    parent_task_id: uuid.UUID | None = None
    linked_knowledge_ids: list[uuid.UUID] = Field(default_factory=list)
