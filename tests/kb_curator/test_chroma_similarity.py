"""P7-T03 §8.3: the Chroma-backed duplicates seam (``chroma_similarity_fn``).

The seam is the production wiring for the duplicates detector: it averages
each item's indexed chunk embeddings (metadata ``item_id``, the shape
``finalize.py`` §4.6 step 6f writes) into one centroid per item and scores
pairs by cosine. These contracts pin the seam itself on a duck-typed
collection — grouping, degradation, shape — while the detector-side rules
(>0.92 filter, newer survivor, tag union, one batch) stay pinned in
``test_service.py``.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from services.knowledge_bank.curator import (
    CHROMA_COLLECTION_NAME,
    DUPLICATE_THRESHOLD,
    chroma_similarity_fn,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

# ── duck-typed collection ────────────────────────────────────────────────────


class _FakeChromaCollection:
    """``.get(where, include)`` over (item_id, vector) chunk rows."""

    def __init__(
        self,
        chunks: list[tuple[str, list[float]]],
        *,
        error: bool = False,
    ) -> None:
        self._chunks = chunks
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def get(self, *, where: dict[str, Any], include: list[str]) -> dict[str, Any]:
        self.calls.append({"where": where, "include": include})
        if self._error:
            raise RuntimeError("chroma unreachable")
        wanted = set(where["item_id"]["$in"])
        ids: list[str] = []
        embeddings: list[list[float]] = []
        metadatas: list[dict[str, str]] = []
        for index, (item_id, vector) in enumerate(self._chunks):
            if item_id not in wanted:
                continue
            ids.append(f"{item_id}-chunk-{index}")
            embeddings.append(vector)
            metadatas.append({"item_id": item_id})
        return {"ids": ids, "embeddings": embeddings, "metadatas": metadatas}


class _Vec:
    """numpy-style embedding (has ``tolist``)."""

    def __init__(self, values: list[float]) -> None:
        self._values = values

    def tolist(self) -> list[float]:
        return self._values


def _group(*ids: str) -> list[dict[str, Any]]:
    return [{"id": item_id, "type": "reference"} for item_id in ids]


# ── pairwise scoring ─────────────────────────────────────────────────────────


def test_near_duplicate_centroids_score_above_the_merge_threshold() -> None:
    left, right = str(101), str(102)
    collection = _FakeChromaCollection(
        [(left, [1.0, 0.0, 0.0]), (right, [0.999, 0.0447, 0.0])]
    )
    pairs = chroma_similarity_fn(collection)(_group(left, right))
    assert pairs == [(left, right, pairs[0][2])]
    assert pairs[0][2] > DUPLICATE_THRESHOLD


def test_orthogonal_items_still_get_a_score_the_seam_is_threshold_free() -> None:
    left, right = str(201), str(202)
    collection = _FakeChromaCollection(
        [(left, [1.0, 0.0, 0.0]), (right, [0.0, 1.0, 0.0])]
    )
    pairs = chroma_similarity_fn(collection)(_group(left, right))
    # The seam returns every comparable pair; the CURATOR applies 0.92.
    assert len(pairs) == 1
    assert pairs[0][2] < 0.05


def test_centroid_is_the_mean_of_an_items_chunk_embeddings() -> None:
    left, right = str(301), str(302)
    # Two chunks [1,0,0]+[0,1,0] average to centroid [0.5,0.5,0]; against
    # [1,0,0] that is cos = 0.5/sqrt(0.5) ≈ 0.707. A seam that used only the
    # FIRST chunk ([1,0,0]) would score 1.0, so this pins the mean.
    collection = _FakeChromaCollection(
        [
            (left, [1.0, 0.0, 0.0]),
            (left, [0.0, 1.0, 0.0]),
            (right, [1.0, 0.0, 0.0]),
        ]
    )
    pairs = chroma_similarity_fn(collection)(_group(left, right))
    assert len(pairs) == 1
    assert 0.70 < pairs[0][2] < 0.71


def test_numpy_style_embeddings_are_handled() -> None:
    left, right = str(401), str(402)
    collection = _FakeChromaCollection(
        [(left, [1.0, 0.0]), (right, _Vec([1.0, 0.0]))]  # type: ignore[list-item]
    )
    pairs = chroma_similarity_fn(collection)(_group(left, right))
    assert pairs[0][2] > 0.99


# ── scoping and degradation ──────────────────────────────────────────────────


def test_query_is_scoped_to_the_groups_item_ids() -> None:
    left, right, other = str(501), str(502), str(503)
    collection = _FakeChromaCollection(
        [(left, [1.0, 0.0]), (right, [1.0, 0.0]), (other, [1.0, 0.0])]
    )
    chroma_similarity_fn(collection)(_group(left, right))
    assert len(collection.calls) == 1
    assert collection.calls[0]["where"]["item_id"]["$in"] == [left, right]
    assert "embeddings" in collection.calls[0]["include"]


def test_items_without_indexed_chunks_are_skipped_not_guessed() -> None:
    left, right = str(601), str(602)
    collection = _FakeChromaCollection([(left, [1.0, 0.0])])
    assert chroma_similarity_fn(collection)(_group(left, right)) == []


def test_collection_failure_degrades_to_no_candidates() -> None:
    left, right = str(701), str(702)
    collection = _FakeChromaCollection([], error=True)
    assert chroma_similarity_fn(collection)(_group(left, right)) == []


def test_empty_group_short_circuits_without_touching_chroma() -> None:
    collection = _FakeChromaCollection([])
    assert chroma_similarity_fn(collection)([]) == []
    assert collection.calls == []


def test_collection_name_is_the_one_finalize_indexes_into() -> None:
    # KBApiDeps.from_runtime and the runtime seam both open this collection;
    # finalize.py upserts chunk embeddings with item_id metadata here.
    assert CHROMA_COLLECTION_NAME == "knowledge_bank"


# ── detector integration (real run_curation over the seam) ──────────────────


def test_run_curation_detects_duplicates_through_the_chroma_seam(
    engine: Engine,
) -> None:
    from tests.kb_curator.test_service import _run, _seed_item

    user = str(uuid.uuid4())
    older = _seed_item(
        engine, user, title="Rust notes", path="/kb/rust-old.md", created_days_ago=90
    )
    newer = _seed_item(
        engine, user, title="Rust notes v2", path="/kb/rust-new.md", created_days_ago=10
    )
    collection = _FakeChromaCollection(
        [(older, [1.0, 0.2, 0.0]), (newer, [1.0, 0.2, 0.0])]
    )
    result = _run(
        engine, user, similarity_fn=chroma_similarity_fn(collection)
    )
    duplicates = result["detectors"]["duplicates"]
    assert len(duplicates) == 1
    assert duplicates[0]["survivor_id"] == newer
    assert duplicates[0]["archived_id"] == older
    assert duplicates[0]["similarity"] > DUPLICATE_THRESHOLD
    assert any(
        batch["detector"] == "duplicates" for batch in result["batches_created"]
    )
