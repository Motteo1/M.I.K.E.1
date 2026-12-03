"""Calendar tables: calendar_account, calendar_event, scheduled_activity
(ARCHITECTURE.md 2.10, Enhancement 1; schedule manager P6-T08)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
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


class ScheduledActivity(UUIDPkMixin, TimestampMixin, Base):
    """``scheduled_activity`` — schedule manager record (P6-T08).

    A user/agent-proposed activity the schedule resolver places into free
    time. ``flexibility`` mirrors the calendar's hard-coding: ``fixed``
    activities are checked against busy windows (conflict → ``conflicted``
    status), ``flexible`` ones slide into the largest free slot their
    priority can claim.
    """

    __tablename__ = "scheduled_activity"
    __table_args__ = (
        Index("ix_scheduled_activity_user_status", "user_id", "resolution_status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    desired_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    desired_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scheduled_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scheduled_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    flexibility: Mapped[str] = mapped_column(String(16), nullable=False, default="flexible")
    resolution_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending"
    )
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=2)
    respect_quiet_hours: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    linked_calendar_event_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("calendar_event.id"), nullable=True
    )
    linked_task_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("task.id"), nullable=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )


class MeetingBrief(UUIDPkMixin, TimestampMixin, Base):
    """``meeting_brief`` — one stored briefing per calendar event (P7-T02).

    ``briefing_json`` carries the structured refs (attendees, KB items,
    conversations, email excerpts, tasks) exactly as returned by the agent;
    ``approval_id`` links the optional Tier-1 briefing-email proposal.
    """

    __tablename__ = "meeting_brief"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_meeting_brief_event"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    event_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("calendar_event.id"), nullable=False
    )
    briefing_md: Mapped[str] = mapped_column(Text, nullable=False)
    briefing_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ready", server_default="ready"
    )
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )


__all__ = ["CalendarAccount", "CalendarEvent", "MeetingBrief", "ScheduledActivity"]
