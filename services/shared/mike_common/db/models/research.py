"""Research table: ``research_session`` (ARCHITECTURE.md §8.5, P7-T05)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class ResearchSession(UUIDPkMixin, TimestampMixin, Base):
    """One on-demand research run (§8.5).

    ``rounds_json``/``findings_json`` keep the executed searches and cited
    findings; ``saved_kb_id`` stays NULL unless a later approval actually saves
    the memo (the agent only ever proposes). ``approval_id`` links the Tier 1
    ``research_memo_save`` proposal.
    """

    __tablename__ = "research_session"
    __table_args__ = (Index("ix_research_session_user_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    rounds_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    findings_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    memo_md: Mapped[str] = mapped_column(Text, nullable=False)
    saved_kb_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("knowledge_item.id"), nullable=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="complete")


__all__ = ["ResearchSession"]
