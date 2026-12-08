"""Agent Planner Service (P2-T18, Enhancement 9).

Roster identity: ``mike.agent_planner`` (ARCHITECTURE.md §8).
"""

from services.agent_planner.service import PlannerService

AGENT_IDENTIFIER = "mike.agent_planner"

__all__ = ["AGENT_IDENTIFIER", "PlannerService"]
