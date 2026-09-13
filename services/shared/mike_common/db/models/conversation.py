"""Conversation memory tables: conversation, conversation_message
(ARCHITECTURE.md 2.9, Enhancement 3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class Conversation(UUIDPkMixin, Base):
    """``conversation`` — chat thread with summary/approval linkage."""

    __tablename__ = "conversation"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    message_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    summary_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unsummarized"
    )
    summary_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    summary_knowledge_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("knowledge_item.id"), nullable=True
    )


class ConversationMessage(UUIDPkMixin, Base):
    """``conversation_message`` — single message incl. tool calls and context."""

    __tablename__ = "conversation_message"
    __table_args__ = (Index("ix_convo_msg_convo_created", "conversation_id", "created_at"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONText(), nullable=True
    )
    tool_response: Mapped[dict[str, Any] | None] = mapped_column(
        JSONText(), nullable=True
    )
    injected_context: Mapped[dict[str, Any] | None] = mapped_column(
        JSONText(), nullable=True
    )
    tokens_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="ui")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


__all__ = ["Conversation", "ConversationMessage"]
