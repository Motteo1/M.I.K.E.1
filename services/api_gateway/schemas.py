"""§3.7 Function Calling (Enhancement 5) API schemas.

Shared by the chat router (``ChatResponse.tool_calls``), the functions
registry endpoint, and the approval engine (state-changing calls).
"""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from typing import Any

from pydantic import BaseModel, Field

__all__ = ["ToolCall", "ToolRegistryItem"]


class ToolCall(BaseModel):
    """One LLM-initiated function call (§4.4 Layer 3 allowlist applies)."""

    call_id: str
    tool_name: str = Field(min_length=1, max_length=64)
    function_name: str = Field(min_length=1, max_length=128)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolRegistryItem(BaseModel):
    """§2.10 tool_registry row — one registered function."""

    id: uuid.UUID
    tool_name: str
    function_name: str
    description: str
    parameters_schema: dict[str, Any]  # JSON-Schema
    is_state_changing: bool
    min_approval_tier: int = Field(ge=0, le=3)
    is_enabled: bool = True
