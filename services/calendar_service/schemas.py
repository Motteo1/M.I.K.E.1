"""§3.8 Calendar (Enhancement 1) API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from datetime import datetime  # noqa: TC003 - required at runtime by pydantic
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = ["CalendarAccountRequest", "CalendarEventRequest"]


class CalendarAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["google", "ics", "local"]
    account_label: str = Field(min_length=1, max_length=128)
    ics_url: str | None = None
    oauth_code: str | None = None

    @model_validator(mode="after")
    def _provider_specific_field(self) -> CalendarAccountRequest:
        if self.provider == "ics" and not self.ics_url:
            raise ValueError("ics provider requires ics_url")
        return self


class CalendarEventRequest(BaseModel):
    account_id: uuid.UUID
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    location: str | None = None
    start_time: datetime
    end_time: datetime
    is_all_day: bool = False
    attendees: list[dict[str, Any]] = Field(default_factory=list)
    reminder_minutes: list[int] = Field(default_factory=lambda: [15, 60])

    @model_validator(mode="after")
    def _end_after_start(self) -> CalendarEventRequest:
        if self.end_time < self.start_time:
            raise ValueError("end_time must not be before start_time")
        return self
