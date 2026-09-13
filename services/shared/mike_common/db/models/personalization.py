"""Personalization tables: interest_keyword, user_location, weather_cache,
notification_rule (ARCHITECTURE.md 2.2)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class InterestKeyword(UUIDPkMixin, Base):
    """``interest_keyword`` — user interest terms with relevance weights."""

    __tablename__ = "interest_keyword"
    __table_args__ = (
        UniqueConstraint("user_id", "keyword", name="uq_interest_keyword_user_keyword"),
        CheckConstraint("weight >= 0 AND weight <= 1", name="ck_interest_weight_range"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    keyword: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    weight: Mapped[float] = mapped_column(Double, nullable=False, default=0.5)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


class UserLocation(UUIDPkMixin, Base):
    """``user_location`` — named coordinates for weather digests."""

    __tablename__ = "user_location"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    lat: Mapped[float] = mapped_column(Double, nullable=False)
    lon: Mapped[float] = mapped_column(Double, nullable=False)
    city_name: Mapped[str] = mapped_column(String(128), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    is_primary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


class WeatherCache(UUIDPkMixin, Base):
    """``weather_cache`` — per-location forecast cache with TTL."""

    __tablename__ = "weather_cache"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    forecast_data: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NotificationRule(UUIDPkMixin, TimestampMixin, Base):
    """``notification_rule`` — scheduled digest/breakthrough delivery rules."""

    __tablename__ = "notification_rule"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    send_time: Mapped[str] = mapped_column(String(32), nullable=False)  # cron or HH:MM
    alert_on_breakthrough: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    delivery_channels: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
