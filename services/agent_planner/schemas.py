"""§3.14 Agent Planner (Enhancement 9) API schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field

__all__ = ["AgentPlanRequest"]


class AgentPlanRequest(BaseModel):
    goal: str = Field(min_length=1)
    max_steps: int = Field(default=20, ge=1, le=100)
    allow_online_tools: bool = False
