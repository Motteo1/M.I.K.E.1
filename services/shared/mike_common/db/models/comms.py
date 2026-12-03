"""Communication tables: outbox_message, inbox_message (ARCHITECTURE.md 2.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText, StringArray


class OutboxMessage(UUIDPkMixin, TimestampMixin, Base):
    """``outbox_message`` — approval-gated email queue (connectivity-aware)."""

    __tablename__ = "outbox_message"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    cc: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    bcc: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONText(), nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class InboxMessage(Base):
    """``inbox_message`` — IMAP/Gmail polled messages awaiting processing."""

    __tablename__ = "inbox_message"
    __table_args__ = (Index("ix_inbox_user_received", "user_id", "received_at"),)

    id: Mapped[uuid.UUID] = mapped_column(
        GUID(), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    message_uid: Mapped[str] = mapped_column(String(255), nullable=False)
    sender: Mapped[str] = mapped_column(String(255), nullable=False)
    recipients: Mapped[list[str]] = mapped_column(StringArray(), nullable=False)
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    body_plain: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    thread_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    ai_draft_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    # P7-T01 (§8.1): last inbox-triage outcome for the one-batch review card.
    triage_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    triaged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


__all__ = ["InboxMessage", "OutboxMessage"]
