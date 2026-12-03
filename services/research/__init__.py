"""§8.5 Research Agent package (``mike.research``, P7-T05).

Module-only: no compose service, no scheduler, no DB writes beyond its own
``research_session`` row and the Tier-1 save proposal. Invoked on demand from
the API gateway (or the chat prefix heuristic).
"""

from services.research.agent import (
    OFFLINE_BANNER,
    ResearchError,
    decompose_question,
    detect_research_trigger,
    normalize_snippet,
    run_research,
)

__all__ = [
    "OFFLINE_BANNER",
    "ResearchError",
    "decompose_question",
    "detect_research_trigger",
    "normalize_snippet",
    "run_research",
]
