"""§8.6 Decision Support Agent package (``mike.decision_support``, P7-T06).

Module-only: no compose service, no scheduler. Pure analysis + a Tier-1 save
proposal; it never mutates tasks, calendar or email.
"""

from services.decision_support.agent import (
    DecisionError,
    detect_decision_trigger,
    extract_options,
    run_decision_support,
)

__all__ = [
    "DecisionError",
    "detect_decision_trigger",
    "extract_options",
    "run_decision_support",
]
