"""Interest-keyword relevance scorer (ARCHITECTURE.md §2.2, §2.6).

``relevance_score`` = sum of matched keyword weights, clamped to [0,1].
Matching is case-insensitive whole-word.  ``is_breakthrough`` fires when
score > ``breakthrough_threshold`` (default 0.95 per notification_rule).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

BREAKTHROUGH_THRESHOLD: Final[float] = 0.95

_WORD_CACHE: dict[str, re.Pattern[str]] = {}


@dataclass(frozen=True)
class InterestKeyword:
    keyword: str
    weight: float

    def __post_init__(self) -> None:
        if not self.keyword:
            raise ValueError("keyword must be non-empty")
        if not 0.0 <= self.weight <= 1.0:
            raise ValueError(f"weight must be within 0..1, got {self.weight}")


@dataclass(frozen=True)
class ScoreResult:
    score: float
    matched_keywords: tuple[str, ...]
    is_breakthrough: bool


def _word_pattern(keyword: str) -> re.Pattern[str]:
    pattern = _WORD_CACHE.get(keyword)
    if pattern is None:
        escaped = re.escape(keyword.lower())
        pattern = re.compile(rf"(?<!\w){escaped}(?!\w)")
        _WORD_CACHE[keyword] = pattern
    return pattern


class RelevanceScorer:
    """Scores free text against a user's weighted interest keywords."""

    def __init__(
        self,
        *,
        interests: list[InterestKeyword],
        breakthrough_threshold: float = BREAKTHROUGH_THRESHOLD,
    ) -> None:
        self._interests = interests
        self._threshold = breakthrough_threshold

    def score(self, text: str) -> float:
        return self.score_with_matches(text).score

    def score_with_matches(self, text: str) -> ScoreResult:
        if not text or not self._interests:
            return ScoreResult(score=0.0, matched_keywords=(), is_breakthrough=False)

        lowered = text.lower()
        score = 0.0
        matched: list[str] = []
        for interest in self._interests:
            if _word_pattern(interest.keyword).search(lowered):
                score += interest.weight
                matched.append(interest.keyword)

        score = min(score, 1.0)
        return ScoreResult(
            score=score,
            matched_keywords=tuple(matched),
            is_breakthrough=score > self._threshold,
        )
