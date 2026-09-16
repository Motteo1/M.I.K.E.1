"""Tests for the interest-keyword relevance scorer (ARCHITECTURE.md §2.2, §2.6).

relevance_score ∈ [0,1] weighted against ``interest_keyword.weight``;
``is_breakthrough`` fires when score > 0.95.
"""

from __future__ import annotations

import pytest

from services.search_notification.scorer import InterestKeyword, RelevanceScorer


def _kw(keyword: str, weight: float) -> InterestKeyword:
    return InterestKeyword(keyword=keyword, weight=weight)


class TestScoring:
    def test_no_interests_scores_zero(self) -> None:
        scorer = RelevanceScorer(interests=[])
        assert scorer.score("Any text at all") == 0.0

    def test_no_match_scores_zero(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.9)])
        assert scorer.score("A story about gardening") == 0.0

    def test_single_match_weighted(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.8)])
        score = scorer.score("Rust 1.80 released with new features")
        assert score == pytest.approx(0.8)

    def test_multiple_matches_sum_clamped_to_one(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.8), _kw("compiler", 0.7)])
        score = scorer.score("Rust compiler news about the compiler")
        assert 0.0 <= score <= 1.0
        assert score > 0.8

    def test_match_is_case_insensitive(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("AI", 0.5)])
        assert scorer.score("ai everywhere") == pytest.approx(0.5)
        assert scorer.score("Ai and Ai") == pytest.approx(0.5)

    def test_whole_word_match_only(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("go", 0.6)])
        # "going" must not match keyword "go".
        assert scorer.score("They are going home") == 0.0
        assert scorer.score("Learn go today") == pytest.approx(0.6)

    def test_matched_keywords_reported(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.8), _kw("go", 0.6)])
        result = scorer.score_with_matches("Rust vs go benchmark")
        assert sorted(result.matched_keywords) == ["go", "rust"]
        assert result.score > 0.0

    def test_zero_weight_interest_never_contributes(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.0)])
        assert scorer.score("rust rust rust") == 0.0


class TestBreakthrough:
    def test_score_above_095_is_breakthrough(self) -> None:
        scorer = RelevanceScorer(
            interests=[_kw("rust", 0.9), _kw("compiler", 0.9)],
            breakthrough_threshold=0.95,
        )
        result = scorer.score_with_matches("Rust compiler shipped rust compiler")
        assert result.score > 0.95
        assert result.is_breakthrough is True

    def test_score_at_or_below_threshold_not_breakthrough(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.9)], breakthrough_threshold=0.95)
        result = scorer.score_with_matches("rust release")
        assert result.is_breakthrough is False

    def test_breakthrough_on_single_heavyweight_keyword(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("urgency", 1.0)], breakthrough_threshold=0.95)
        result = scorer.score_with_matches("URGENCY: emergency news")
        assert result.is_breakthrough is True

    def test_custom_threshold(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("ai", 0.5)], breakthrough_threshold=0.4)
        assert scorer.score_with_matches("ai models").is_breakthrough is True


class TestInputValidation:
    def test_weight_above_one_rejected(self) -> None:
        with pytest.raises(ValueError, match=r"0.*1"):
            InterestKeyword(keyword="x", weight=1.5)

    def test_negative_weight_rejected(self) -> None:
        with pytest.raises(ValueError, match=r"0.*1"):
            InterestKeyword(keyword="x", weight=-0.1)

    def test_empty_keyword_rejected(self) -> None:
        with pytest.raises(ValueError, match="keyword"):
            InterestKeyword(keyword="", weight=0.5)

    def test_empty_text_scores_zero(self) -> None:
        scorer = RelevanceScorer(interests=[_kw("rust", 0.8)])
        assert scorer.score("") == 0.0
