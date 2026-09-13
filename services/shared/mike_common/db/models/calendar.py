"""Calendar tables: calendar_account, calendar_event
(ARCHITECTURE.md 2.10, Enhancement 1)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, IntegerArray, JSONText


class CalendarAccount(UUIDPkMixin, Base):
    """``calendar_account`` — Google OAuth / ICS / local provider binding."""

    __tablename__ = "calendar_account"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    account_label: Mapped[str] = mapped_column(String(64), nullable=False)
    oauth_credentials: Mapped[dict[str, Any] | None] = mapped_column(
        JSONText(), nullable=True
    )  # pgcrypto-encrypted at rest in PG (Phase 4)
    calendar_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    ics_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    sync_token: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class CalendarEvent(UUIDPkMixin, TimestampMixin, Base):
    """``calendar_event`` — provider-synced or Mike-created event."""

    __tablename__ = "calendar_event"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    account_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("calendar_account.id"), nullable=False
    )
    external_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(String(512), nullable=True)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_all_day: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    attendees: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONText(), nullable=False, default=list
    )
    recurrence_rule: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reminder_minutes: Mapped[list[int]] = mapped_column(
        IntegerArray(), nullable=False, default=lambda: [15, 60]
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="confirmed")
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="local")


__all__ = ["CalendarAccount", "CalendarEvent"]
