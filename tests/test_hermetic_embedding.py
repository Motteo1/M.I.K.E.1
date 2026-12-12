"""Contract for the hermetic test embedder (``tests/hermetic_embedding.py``).

Chroma's default embedder downloads an ONNX model on first use, so any test
that relied on it failed whenever the network was unavailable. The KB
pipeline tests assert stage -> index -> retrieve behaviour, not model quality,
so they use this deterministic bag-of-words embedder instead. The real model
is still exercised by the live drill (the image pins it); set
``MIKE_TEST_REAL_EMBEDDER=1`` to use it in these tests.
"""
from __future__ import annotations

import math

import pytest

from tests.hermetic_embedding import HashingBagOfWordsEmbedding, kb_embedding_function

DOCS = [
    "quarterly expense report and budget reconciliation",
    "japan trip itinerary temples and trains",
    "sourdough starter feeding schedule",
]


def _cos(a: object, b: object) -> float:
    import numpy as np

    va, vb = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return float(va @ vb)


def test_deterministic_across_instances() -> None:
    first = HashingBagOfWordsEmbedding()(DOCS)
    second = HashingBagOfWordsEmbedding()(DOCS)
    for a, b in zip(first, second, strict=True):
        assert list(a) == list(b)


def test_vectors_are_unit_length_and_fixed_width() -> None:
    vectors = HashingBagOfWordsEmbedding()([*DOCS, ""])
    assert {len(v) for v in vectors} == {HashingBagOfWordsEmbedding.DIMENSIONS}
    for v in vectors:
        assert math.isclose(sum(float(x) * float(x) for x in v), 1.0, rel_tol=1e-5)


def test_case_and_punctuation_do_not_change_the_vector() -> None:
    emb = HashingBagOfWordsEmbedding()
    a, b = emb(["Budget, Reconciliation!"])[0], emb(["budget reconciliation"])[0]
    assert _cos(a, b) == pytest.approx(1.0, abs=1e-6)


def test_shared_words_rank_above_unrelated_text() -> None:
    emb = HashingBagOfWordsEmbedding()
    query = emb.embed_query(["expense budget finance"])[0]
    scores = [_cos(query, d) for d in emb(DOCS)]
    assert scores.index(max(scores)) == 0, scores


def test_embed_query_accepts_a_string_or_a_list() -> None:
    emb = HashingBagOfWordsEmbedding()
    assert len(emb.embed_query("budget")) == 1
    assert len(emb.embed_query(["budget", "trip"])) == 2


def test_default_selection_is_hermetic_without_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MIKE_TEST_REAL_EMBEDDER", raising=False)
    assert isinstance(kb_embedding_function(), HashingBagOfWordsEmbedding)


def test_hermetic_embedder_never_touches_the_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    def _boom(*_a: object, **_k: object) -> None:
        raise AssertionError("embedding must not open a network connection")

    monkeypatch.setattr(socket, "create_connection", _boom)
    monkeypatch.setattr(socket.socket, "connect", _boom)
    HashingBagOfWordsEmbedding()(DOCS)


def test_works_as_a_chroma_collection_embedding_function() -> None:
    chromadb = pytest.importorskip("chromadb")
    client = chromadb.EphemeralClient()
    col = client.get_or_create_collection(
        "hermetic-embedder-contract", embedding_function=kb_embedding_function()
    )
    col.add(
        ids=["finance", "travel", "cooking"],
        documents=DOCS,
        metadatas=[{"d": "Finance"}, {"d": "Travel"}, {"d": "Cooking"}],
    )
    hits = col.query(query_texts=["expense budget finance"], n_results=3)
    assert hits["metadatas"][0][0]["d"] == "Finance"
