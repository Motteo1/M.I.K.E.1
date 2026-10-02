"""Tool-recommender signal contracts (RED first).

Signals are the raw "needs, patterns and searches" material: weighted
interest keywords, search-query text, and task titles — aggregated into
ranked terms/phrases the recommender must cite as evidence.
"""

from __future__ import annotations

from services.tool_recommender.signals import (
    SignalSet,
    rank_interests,
    rank_phrases,
)


def test_rank_interests_sorts_by_weight_and_dedupes() -> None:
    rows: list[tuple[str, float]] = [
        ("Hiking", 0.4),
        ("hiking", 0.9),
        ("AI", 0.5),
        ("", 0.8),
        ("   ", 0.7),
    ]
    ranked = rank_interests(rows)
    # Case-insensitive dedupe keeps the strongest row; blanks are dropped.
    assert [term for term, _w in ranked] == ["hiking", "AI"]
    assert ranked[0][1] == 0.9


def test_rank_interests_caps_and_orders_deterministically() -> None:
    rows = [(f"topic{i:02d}", i / 100) for i in range(30)]
    ranked = rank_interests(rows)
    assert len(ranked) == 20, "signal lists must be capped"
    assert ranked == sorted(ranked, key=lambda kv: (-kv[1], kv[0]))


def test_rank_phrases_counts_frequency_and_dedupes_case() -> None:
    texts = ["hiking routes", "Hiking Routes", "daily report", "hiking routes"]
    ranked = rank_phrases(texts)
    assert len(ranked) == 2, "case-insensitive dedupe of exact phrases"
    assert ranked[0][0].lower() == "hiking routes"
    assert ranked[0][1] == 1.0, "weights normalize to the top frequency"


def test_rank_phrases_ties_are_alphabetical() -> None:
    ranked = rank_phrases(["beta idea", "alpha idea"])
    assert [t for t, _w in ranked] == ["alpha idea", "beta idea"]


def test_rank_phrases_ignores_blanks_and_caps() -> None:
    ranked = rank_phrases(["", "   "] + [f"idea {i:02d}" for i in range(25)])
    assert len(ranked) == 20


def test_signalset_terms_are_normalized() -> None:
    empty = SignalSet()
    assert empty.is_empty
    assert empty.terms == frozenset()

    signals = SignalSet(
        interests=(("Machine Learning", 0.9),),
        searches=(("ml news", 0.8),),
        task_terms=(("ML Report", 0.6),),
        existing_tools=("Foo",),
    )
    assert not signals.is_empty
    # Normalized (lowercase, alnum-only) so evidence matching is stable.
    assert {"machinelearning", "mlnews", "mlreport"} <= signals.terms
    assert "foo" not in signals.terms, "existing tools are not signals"
