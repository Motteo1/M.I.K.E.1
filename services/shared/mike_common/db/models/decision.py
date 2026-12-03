"""Decision table: ``decision_session`` (ARCHITECTURE.md §8.6, P7-T06)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class DecisionSession(UUIDPkMixin, TimestampMixin, Base):
    """One on-demand decision-structuring run (§8.6).

    ``evidence_json`` keeps the four evidence groups (KB, tasks, conversations,
    audit); ``gaps_json`` what is missing. ``saved_kb_id`` stays NULL unless a
    later approval saves the memo — the agent never saves and never proposes
    task/calendar/email changes.
    """

    __tablename__ = "decision_session"
    __table_args__ = (Index("ix_decision_session_user_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    options_json: Mapped[list[str]] = mapped_column(JSONText(), nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    gaps_json: Mapped[list[str]] = mapped_column(JSONText(), nullable=False)
    memo_md: Mapped[str] = mapped_column(Text, nullable=False)
    saved_kb_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("knowledge_item.id"), nullable=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="complete")


__all__ = ["DecisionSession"]
