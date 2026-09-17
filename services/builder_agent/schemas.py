"""§3.6 Tools Registry & Builder API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from typing import Literal

from pydantic import BaseModel, Field

__all__ = ["BuilderJobStatus", "BuilderRequest", "RegisteredToolResponse"]


class BuilderRequest(BaseModel):
    command: str = Field(min_length=1)  # natural language build command
    project_name: str = Field(min_length=1, max_length=64)
    urgency: Literal["low", "medium", "high", "critical"] | None = None


class BuilderJobStatus(BaseModel):
    job_id: uuid.UUID
    status: str
    progress_pct: int = Field(ge=0, le=100)
    current_stage: str
    risk_score: float = Field(ge=0.0, le=1.0)
    scope_breakdown: dict[str, float]
    tests_passed: bool | None = None
    lint_passed: bool | None = None
    files_count: int = Field(ge=0)
    image_tag: str | None = None
    approval_id: uuid.UUID | None = None
    logs: list[str] = Field(default_factory=list)


class RegisteredToolResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    status: str
    version: str
    public_url: str | None = None
    risk_exposure: dict[str, object]
    internet_required: bool
    functions_count: int = Field(ge=0)
