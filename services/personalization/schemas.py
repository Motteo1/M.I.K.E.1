"""§3.5 Personalization API schemas: interests, locations, notification rules."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

__all__ = ["InterestRequest", "LocationRequest", "NotificationRuleRequest"]


class InterestRequest(BaseModel):
    keyword: str = Field(min_length=1, max_length=128)
    category: str | None = None
    weight: float = Field(default=0.5, ge=0.0, le=1.0)


class LocationRequest(BaseModel):
    label: str = "Home"
    city_name: str = Field(min_length=1, max_length=128)
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)
    timezone: str = Field(min_length=1, max_length=64)
    is_primary: bool = False


class NotificationRuleRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    filters: dict[str, Any]  # {keywords, min_score, categories}
    send_time: str  # HH:MM or cron expression
    alert_on_breakthrough: bool = False
    delivery_channels: dict[str, bool]
    active: bool = True

    @field_validator("send_time")
    @classmethod
    def _validate_send_time(cls, v: str) -> str:
        v = v.strip()
        if "*" in v:  # cron expression
            return v
        parts = v.split(":")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            hour, minute = int(parts[0]), int(parts[1])
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return v
        raise ValueError("send_time must be HH:MM or a cron expression")
