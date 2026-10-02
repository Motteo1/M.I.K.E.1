"""Signal aggregation for tool recommendations (P6-T07).

Turns the user's own material — weighted interest keywords, search-query
text, and task titles — into ranked, deduplicated signal phrases, plus
the existing-tool exclusion list. Pure functions and frozen data only:
no I/O, no state, nothing that can act on the world.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

MAX_SIGNALS = 20
_MIN_TERM_LEN = 3

__all__ = [
    "MAX_SIGNALS",
    "SignalSet",
    "normalize_term",
    "rank_interests",
    "rank_phrases",
]


def normalize_term(text: str) -> str:
    """Lowercase, alnum-only form used for evidence matching."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _clean(text: str) -> str:
    return " ".join(text.split())


def rank_interests(rows: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
    """Strongest interest keywords first; case-insensitive dedupe keeps the
    highest weight; blanks dropped; capped at ``MAX_SIGNALS``."""
    best: dict[str, tuple[str, float]] = {}
    for keyword, weight in rows:
        term = _clean(keyword)
        if not term:
            continue
        key = term.lower()
        current = best.get(key)
        if current is None or weight > current[1]:
            best[key] = (term, weight)
    ranked = sorted(best.values(), key=lambda kv: (-kv[1], kv[0].lower()))
    return ranked[:MAX_SIGNALS]


def rank_phrases(texts: Sequence[str]) -> list[tuple[str, float]]:
    """Frequency-ranked phrases (search queries, task titles); case-insensitive
    dedupe of exact phrases; weights normalized to the top frequency; capped."""
    counts: dict[str, tuple[str, int]] = {}
    for text in texts:
        phrase = _clean(text)
        if not phrase:
            continue
        key = phrase.lower()
        if key in counts:
            counts[key] = (counts[key][0], counts[key][1] + 1)
        else:
            counts[key] = (phrase, 1)
    if not counts:
        return []
    top = max(count for _phrase, count in counts.values())
    ranked = sorted(
        ((phrase, count / top) for phrase, count in counts.values()),
        key=lambda kv: (-kv[1], kv[0].lower()),
    )
    return ranked[:MAX_SIGNALS]


@dataclass(frozen=True)
class SignalSet:
    """Everything the recommender is allowed to cite as evidence."""

    interests: tuple[tuple[str, float], ...] = ()
    searches: tuple[tuple[str, float], ...] = ()
    task_terms: tuple[tuple[str, float], ...] = ()
    existing_tools: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.interests or self.searches or self.task_terms)

    @property
    def terms(self) -> frozenset[str]:
        """Normalized (>=3 chars) phrases available for evidence matching.

        Existing tools are deliberately excluded: they are an exclusion
        list, not a source of suggestions.
        """
        out: set[str] = set()
        for phrase, _weight in (*self.interests, *self.searches, *self.task_terms):
            norm = normalize_term(phrase)
            if len(norm) >= _MIN_TERM_LEN:
                out.add(norm)
        return frozenset(out)
