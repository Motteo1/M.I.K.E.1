"""§3.13 Code Review (Enhancement 8) API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic

from pydantic import BaseModel, Field

__all__ = ["CodeReviewRequest"]


class CodeReviewRequest(BaseModel):
    tool_id: uuid.UUID
    commit_hash: str | None = Field(default=None, max_length=64)  # HEAD if omitted
    diff_against: str | None = Field(default=None, max_length=64)
