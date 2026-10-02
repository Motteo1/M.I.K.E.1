"""Tool recommendations: mine the user's signals, propose evidence-backed
tools to ask for next. Read-only by design — proposing is the entire
capability here; execution lives elsewhere behind approvals."""

from __future__ import annotations

from .recommender import (
    MAX_LIMIT,
    MAX_SUGGESTIONS,
    ToolRecommender,
    build_prompt,
    heuristic_suggestions,
    parse_suggestions,
)
from .schemas import ScopeHint, ToolSuggestion
from .signals import SignalSet, rank_interests, rank_phrases

__all__ = [
    "MAX_LIMIT",
    "MAX_SUGGESTIONS",
    "ScopeHint",
    "SignalSet",
    "ToolRecommender",
    "ToolSuggestion",
    "build_prompt",
    "heuristic_suggestions",
    "parse_suggestions",
    "rank_interests",
    "rank_phrases",
]
