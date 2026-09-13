"""Code review table (ARCHITECTURE.md 2.15, Enhancement 8)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, SmallInteger, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class CodeReview(UUIDPkMixin, Base):
    """``code_review`` — LLM review of a tool commit with findings + score."""

    __tablename__ = "code_review"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    tool_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("registered_tool.id"), nullable=False
    )
    git_repo: Mapped[str] = mapped_column(String(512), nullable=False)
    commit_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    diff_against: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewer: Mapped[str] = mapped_column(String(16), nullable=False, default="mike")
    findings: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    overall_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    suggested_patch_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("system_patch.id"), nullable=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


__all__ = ["CodeReview"]
