"""Pydantic shapes for tool recommendations (P6-T07)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

__all__ = ["ScopeHint", "ToolSuggestion"]


class ScopeHint(BaseModel):
    """Advisory scope for a suggested tool.

    The Dimension Analyzer recomputes the authoritative risk/scope scores
    when an actual job is submitted — this hint only helps a human decide
    what to ask for next.
    """

    ports: list[int] = Field(default_factory=list)
    volumes: list[str] = Field(default_factory=list)
    network: str = "none"


class ToolSuggestion(BaseModel):
    """One recommended tool: evidence-backed, build-ready, never executable."""

    name: str = Field(min_length=1, max_length=64)
    command: str = Field(min_length=1, max_length=512)
    why: str = Field(min_length=1, max_length=512)
    evidence: list[str] = Field(default_factory=list, max_length=8)
    score: float = Field(ge=0.0, le=1.0)
    scope: ScopeHint = Field(default_factory=ScopeHint)

    @field_validator("evidence", mode="before")
    @classmethod
    def _trim_evidence(cls, value: object) -> object:
        """Cap evidence entries instead of rejecting an otherwise good item."""
        if isinstance(value, list) and len(value) > 8:
            return value[:8]
        return value
