"""§8.3 Knowledge Curator Agent (``mike.kb_curator``, P7-T03).

Keeps the Knowledge Bank healthy with four local-data detectors:

- **duplicates** — pairs above ``DUPLICATE_THRESHOLD`` (0.92) merge into the
  NEWER item, preserving the union of tags and citing the surviving path and
  both hashes. Never across different ``type``s (idea ≠ meeting ≠ reference).
  Similarity is an injected seam (``similarity_fn``); offline it is unavailable
  and the detector reports nothing rather than guessing.
- **stale** — ``last_accessed_at`` older than ``MIKE_KB_STALE_MONTHS`` (6)
  proposes **archive**, never delete (§4.6 archive life-cycle). Principal-created
  items (``source="manual"``) newer than 90 days are protected.
- **orphans** — an item whose path has no file behind it: alert only, never a
  file operation. Filesystem access is an injected seam (``file_exists_fn``).
- **gaps** — repeated low-relevance questions (score < 0.5, ≥ 3 in 30 days)
  become a "note we should have" stub proposal.

Every proposal is a Tier 1 approval (§4.3 floors ``kb_duplicate_merge``,
``kb_archive``, ``kb_gap_note``); one ``approval_batch`` per detector category,
never an empty batch. A clean run is written to ``audit_log`` (§4.7) instead.
Nothing here touches the KB volumes directly — the KB service API performs the
eventual moves with a valid approval token.

``auto`` mode (the n8n trigger) is the backlog guard: with fewer than
``BACKLOG_THRESHOLD`` (50) items created since the last run it records a
``skipped`` run and returns without scanning.
"""

from __future__ import annotations

import json
import math
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from mike_common.timeutil import as_utc as _as_utc

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.engine import Engine

DEFAULT_STALE_MONTHS = 6
DUPLICATE_THRESHOLD = 0.92
GAP_SCORE_THRESHOLD = 0.5
GAP_MIN_OCCURRENCES = 3
GAP_WINDOW_DAYS = 30
USER_CURATED_PROTECT_DAYS = 90
BACKLOG_THRESHOLD = 50
MAX_ITEMS = 1000

#: The Chroma collection the KB service indexes into (``finalize.py`` upserts
#: chunk embeddings here; ``KBApiDeps.from_runtime`` opens the same name).
CHROMA_COLLECTION_NAME = "knowledge_bank"

#: Duplicates-seam contract: one type-group of items → candidate pairs with
#: similarity scores (the curator applies ``DUPLICATE_THRESHOLD`` itself).
SimilarityFn = Callable[[list[dict[str, Any]]], list[tuple[str, str, float]]]

DETECTORS = ("duplicates", "stale", "orphans", "gaps")
_PROFILE = "default_generic"


class CuratorError(Exception):
    """Raised for invalid curation requests."""


def stale_months() -> int:
    raw = os.environ.get("MIKE_KB_STALE_MONTHS", str(DEFAULT_STALE_MONTHS))
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_STALE_MONTHS


def _item_dict(row: Any) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "path": str(row["path"]),
        "file_hash": str(row["file_hash"]),
        "title": str(row["title"]),
        "type": str(row["type"]),
        "tags": list(row["tags"] or []),
        "source": str(row["source"]),
        "status": str(row["status"]),
        "created_at": _as_utc(row["created_at"]),
        "last_accessed_at": (
            _as_utc(row["last_accessed_at"]) if row["last_accessed_at"] else None
        ),
    }


def _load_items(engine: Engine, user_id: str) -> list[dict[str, Any]]:
    from mike_common.db import Base

    table = Base.metadata.tables["knowledge_item"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.status == "active")
            .order_by(table.c.created_at)
            .limit(MAX_ITEMS)
        ).mappings().fetchall()
    return [_item_dict(row) for row in rows]


def _default_file_exists(path: str) -> bool:
    from pathlib import Path

    root = Path(os.environ.get("MIKE_KB_ROOT", "/kb"))
    relative = path.lstrip("/")
    if relative.startswith("kb/"):
        relative = relative[len("kb/"):]
    return (root / relative).is_file()


# ── Chroma-backed similarity seam (§8.3 duplicates detector) ────────────────────


def _centroid(vectors: Sequence[Sequence[float]]) -> list[float] | None:
    """Mean vector of an item's chunk embeddings (None when nothing usable)."""
    if not vectors:
        return None
    size = len(vectors[0])
    total = [0.0] * size
    used = 0
    for vector in vectors:
        if len(vector) != size:
            continue
        used += 1
        for index, value in enumerate(vector):
            total[index] += float(value)
    if used == 0:  # pragma: no cover - defensive: first vector sizes the sum
        return None
    return [value / used for value in total]


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Cosine similarity; 0.0 for zero vectors (never comparable → never a pair)."""
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    norm_left = math.sqrt(sum(a * a for a in left))
    norm_right = math.sqrt(sum(b * b for b in right))
    if norm_left == 0.0 or norm_right == 0.0:
        return 0.0
    return dot / (norm_left * norm_right)


def chroma_similarity_fn(collection: Any) -> SimilarityFn:
    """Duplicates seam over the KB Chroma collection (§8.3, P7-T03).

    Every finalized item indexes its chunks with metadata ``item_id``
    (``finalize.py`` §4.6 step 6f); this seam averages each item's chunk
    embeddings into one centroid and scores a pair by the cosine of its
    centroids. Items with no indexed chunks cannot be compared and are
    skipped; any collection failure — or an unreachable Chroma — yields an
    empty candidate list for the group, so the detector reports nothing
    rather than guessing (the offline contract above). The curator applies
    ``DUPLICATE_THRESHOLD`` itself; the seam stays threshold-free.
    """

    def _similarity(group: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        ids = [str(item["id"]) for item in group]
        if not ids:
            return []
        try:
            result = collection.get(
                where={"item_id": {"$in": ids}},
                include=["embeddings", "metadatas"],
            )
        except Exception:
            return []  # offline contract: report nothing, never guess
        chunk_vectors: dict[str, list[list[float]]] = {}
        metadatas = list(result.get("metadatas") or [])
        embeddings = list(result.get("embeddings") or [])
        for index, metadata in enumerate(metadatas):
            if index >= len(embeddings) or not isinstance(metadata, dict):
                continue
            item_id = str(metadata.get("item_id") or "")
            if not item_id or item_id not in ids:
                continue
            raw = embeddings[index]
            if raw is None:
                continue
            values = [float(x) for x in (raw.tolist() if hasattr(raw, "tolist") else raw)]
            if values:
                chunk_vectors.setdefault(item_id, []).append(values)
        centroids: dict[str, list[float]] = {}
        for item_id, vectors in chunk_vectors.items():
            centroid = _centroid(vectors)
            if centroid is not None:
                centroids[item_id] = centroid
        pairs: list[tuple[str, str, float]] = []
        known = [item_id for item_id in ids if item_id in centroids]
        for position, left in enumerate(known):
            for right in known[position + 1 :]:
                pairs.append((left, right, _cosine(centroids[left], centroids[right])))
        return pairs

    return _similarity


# ── Detectors ───────────────────────────────────────────────────────────────


def _detect_duplicates(
    items: Sequence[dict[str, Any]],
    similarity_fn: Callable[[list[dict[str, Any]]], list[tuple[str, str, float]]] | None,
    skipped: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if similarity_fn is None:
        return []
    by_id = {item["id"]: item for item in items}
    proposals: list[dict[str, Any]] = []
    # T10 pre-filter: cross-type merges can never match (rule above), so the
    # seam only ever sees one type's items — O(sum n_t²) pairs instead of
    # O(n²) over the whole bank.
    candidates: list[tuple[str, str, float]] = []
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault(item["type"], []).append(item)
    for group in groups.values():
        if len(group) >= 2:
            candidates.extend(similarity_fn(group))
    for left_id, right_id, score in candidates:
        left, right = by_id.get(left_id), by_id.get(right_id)
        if left is None or right is None or score <= DUPLICATE_THRESHOLD:
            continue
        if left["type"] != right["type"]:
            skipped.append(
                {"detector": "duplicates", "reason": "different_type", "ids": [left_id, right_id]}
            )
            continue
        if (left["created_at"], left["id"]) >= (right["created_at"], right["id"]):
            survivor, archived = left, right
        else:
            survivor, archived = right, left
        proposals.append(
            {
                "survivor_id": survivor["id"],
                "archived_id": archived["id"],
                "survivor_title": survivor["title"],
                "archived_title": archived["title"],
                "survivor_path": survivor["path"],
                "archived_path": archived["path"],
                "survivor_hash": survivor["file_hash"],
                "archived_hash": archived["file_hash"],
                "tags": sorted({*survivor["tags"], *archived["tags"]}),
                "similarity": score,
            }
        )
    return proposals


def _detect_stale(
    items: Sequence[dict[str, Any]], now: datetime, skipped: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    cutoff = now - timedelta(days=stale_months() * 30)
    protect_after = now - timedelta(days=USER_CURATED_PROTECT_DAYS)
    proposals: list[dict[str, Any]] = []
    for item in items:
        reference = item["last_accessed_at"] or item["created_at"]
        if reference >= cutoff:
            continue
        if item["source"] == "manual" and item["created_at"] >= protect_after:
            skipped.append(
                {"detector": "stale", "reason": "user_curated_protected", "id": item["id"]}
            )
            continue
        proposals.append(
            {
                "item_id": item["id"],
                "title": item["title"],
                "path": item["path"],
                "archive": True,
                "last_accessed_at": (
                    item["last_accessed_at"].isoformat() if item["last_accessed_at"] else None
                ),
                "created_at": item["created_at"].isoformat(),
                "file_hash": item["file_hash"],
            }
        )
    return proposals


def _detect_orphans(
    items: Sequence[dict[str, Any]], file_exists_fn: Callable[[str], bool]
) -> list[dict[str, Any]]:
    return [
        {
            "item_id": item["id"],
            "title": item["title"],
            "path": item["path"],
            "file_hash": item["file_hash"],
            "alert_only": True,
        }
        for item in items
        if not file_exists_fn(item["path"])
    ]


def _detect_gaps(
    engine: Engine, user_id: str, now: datetime
) -> list[dict[str, Any]]:
    from mike_common.db import Base

    table = Base.metadata.tables["audit_log"]
    since = now - timedelta(days=GAP_WINDOW_DAYS)
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.metadata, table.c.timestamp)
            .where(table.c.action.in_(["kb.search", "knowledge.search"]))
            .where(table.c.timestamp >= since)
            .limit(5000)
        ).fetchall()
    counts: dict[str, list[str]] = {}
    for metadata_raw, _ts in rows:
        try:
            metadata = metadata_raw if isinstance(metadata_raw, dict) else json.loads(
                metadata_raw or "{}"
            )
        except (TypeError, ValueError):
            continue
        if str(metadata.get("user_id")) != user_id:
            continue
        query = " ".join(str(metadata.get("query") or "").lower().split())
        score = metadata.get("score")
        if not query or score is None:
            continue
        try:
            if float(score) >= GAP_SCORE_THRESHOLD:
                continue
        except (TypeError, ValueError):
            continue
        counts.setdefault(query, []).append(query)
    return [
        {
            "topic": query,
            "title": f"Note we should have: {query}",
            "description": f"Write a short note answering: {query}",
            "occurrences": len(occurrences),
            "window_days": GAP_WINDOW_DAYS,
            "best_score": GAP_SCORE_THRESHOLD,
        }
        for query, occurrences in counts.items()
        if len(occurrences) >= GAP_MIN_OCCURRENCES
    ]


# ── Persistence helpers ─────────────────────────────────────────────────────


def _batch_and_propose(
    engine: Engine,
    *,
    user_id: str,
    now: datetime,
    detector: str,
    action_type: str,
    proposals: list[dict[str, Any]],
    summarise: Callable[[dict[str, Any]], str],
    diff_of: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    from mike_common.approval.engine import ApprovalEngine
    from mike_common.db import Base

    batch_id = uuid.uuid4()
    engine_obj = ApprovalEngine()
    tier_result = engine_obj.evaluate(
        action_type,
        risk_score=0.2,
        urgency_score=0.1,
        scope_score=0.2,
        profile=_PROFILE,
        user_id=user_id,
    )
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["approval_batch"].insert().values(
                id=batch_id,
                user_id=uuid.UUID(user_id),
                title=f"KB curation — {detector} ({len(proposals)})",
                description=f"mike.kb_curator {detector} proposals (§8.3)",
                max_tier=int(tier_result.tier),
                size=len(proposals),
                status="pending",
            )
        )
        for proposal in proposals:
            conn.execute(
                Base.metadata.tables["approval_request"].insert().values(
                    id=uuid.uuid4(),
                    requester=uuid.UUID(user_id),
                    actor_service="knowledge_bank",
                    batch_id=batch_id,
                    action_type=action_type,
                    summary=summarise(proposal)[:512],
                    diff=json.dumps(diff_of(proposal), sort_keys=True),
                    risk_level="low",
                    risk_score=0.2,
                    urgency_score=0.1,
                    scope_score=0.2,
                    tier=int(tier_result.tier),
                    tier_reasoning=f"{tier_result.reasoning}; detector={detector}",
                    context_profile=_PROFILE,
                    expires_at=getattr(tier_result, "expires_at", None)
                    or now + timedelta(days=7),
                    status="pending",
                )
            )
    return {"detector": detector, "batch_id": str(batch_id), "size": len(proposals), "action_type": action_type}


def _record_run(
    engine: Engine,
    *,
    user_id: str,
    now: datetime,
    status: str,
    detectors: dict[str, list[dict[str, Any]]],
    batches: list[dict[str, Any]],
    summary_md: str,
) -> str:
    from mike_common.db import Base

    run_id = uuid.uuid4()
    counts = {name: len(detectors[name]) for name in DETECTORS}
    report = {
        "run_at": now.isoformat(),
        "detectors": detectors,
        "batches_created": batches,
    }
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["kb_curation_run"].insert().values(
                id=run_id,
                user_id=uuid.UUID(user_id),
                run_at=now,
                status=status,
                duplicates_count=counts["duplicates"],
                stale_count=counts["stale"],
                orphans_count=counts["orphans"],
                gaps_count=counts["gaps"],
                report_json=json.dumps(report, sort_keys=True),
                batches_json=json.dumps(batches, sort_keys=True),
                summary_md=summary_md,
            )
        )
        conn.execute(
            Base.metadata.tables["audit_log"].insert().values(
                id=uuid.uuid4(),
                timestamp=now,
                actor="knowledge_bank",
                actor_type="service",
                action="kb_curator.run",
                target=f"run:{run_id}",
                **{
                    "metadata": {
                        "agent": "mike.kb_curator",
                        "user_id": user_id,
                        "counts": counts,
                        "batches": len(batches),
                        "status": status,
                    }
                },
                result="success",
            )
        )
    return str(run_id)


def _new_items_since_last_run(engine: Engine, user_id: str, now: datetime) -> int:
    from mike_common.db import Base

    runs = Base.metadata.tables["kb_curation_run"]
    items = Base.metadata.tables["knowledge_item"]
    with engine.connect() as conn:
        last = conn.execute(
            select(runs.c.run_at)
            .where(runs.c.user_id == uuid.UUID(user_id))
            .order_by(runs.c.run_at.desc())
            .limit(1)
        ).fetchone()
        since = _as_utc(last[0]) if last else now - timedelta(days=365)
        count = conn.execute(
            select(items.c.id)
            .where(items.c.user_id == uuid.UUID(user_id))
            .where(items.c.created_at > since)
        ).fetchall()
    return len(count)


def _summary(detectors: dict[str, list[dict[str, Any]]], batches: int) -> str:
    total = sum(len(v) for v in detectors.values())
    if total == 0:
        return "No issues found — Knowledge Bank is clean; run logged to audit."
    parts = [f"{len(v)} {name}" for name, v in detectors.items() if v]
    return (
        f"Knowledge Bank curation: {', '.join(parts)}. "
        f"{batches} proposal batch(es) awaiting approval."
    )


def run_curation(
    engine: Engine,
    *,
    user_id: str,
    now: datetime | None = None,
    similarity_fn: Callable[[list[dict[str, Any]]], list[tuple[str, str, float]]] | None = None,
    file_exists_fn: Callable[[str], bool] | None = None,
    auto: bool = False,
) -> dict[str, Any]:
    """Run the four detectors and persist the weekly report."""
    reference = now or datetime.now(UTC)

    if auto:
        new_items = _new_items_since_last_run(engine, user_id, reference)
        if new_items < BACKLOG_THRESHOLD:
            summary = (
                f"Skipped: {new_items} new item(s) since the last run "
                f"(< {BACKLOG_THRESHOLD})."
            )
            detectors: dict[str, list[dict[str, Any]]] = {name: [] for name in DETECTORS}
            run_id = _record_run(
                engine,
                user_id=user_id,
                now=reference,
                status="skipped",
                detectors=detectors,
                batches=[],
                summary_md=summary,
            )
            return {
                "run_id": run_id,
                "run_at": reference.isoformat(),
                "skipped": True,
                "reason": "insufficient_new_items",
                "detectors": detectors,
                "batches_created": [],
                "counts": {name: 0 for name in DETECTORS},
                "summary_md": summary,
            }

    items = _load_items(engine, user_id)
    skipped: list[dict[str, Any]] = []
    duplicates = _detect_duplicates(items, similarity_fn, skipped)
    stale = _detect_stale(items, reference, skipped)
    orphans = _detect_orphans(items, file_exists_fn or _default_file_exists)
    gaps = _detect_gaps(engine, user_id, reference)
    detectors = {
        "duplicates": duplicates,
        "stale": stale,
        "orphans": orphans,
        "gaps": gaps,
    }

    batches: list[dict[str, Any]] = []
    if duplicates:
        batches.append(
            _batch_and_propose(
                engine,
                user_id=user_id,
                now=reference,
                detector="duplicates",
                action_type="kb_duplicate_merge",
                proposals=duplicates,
                summarise=lambda p: f"Merge duplicate: {p['archived_title']} → {p['survivor_title']}",
                diff_of=lambda p: {k: p[k] for k in (
                    "survivor_id", "archived_id", "survivor_path", "archived_path",
                    "survivor_hash", "archived_hash", "tags", "similarity",
                )},
            )
        )
    if stale:
        batches.append(
            _batch_and_propose(
                engine,
                user_id=user_id,
                now=reference,
                detector="stale",
                action_type="kb_archive",
                proposals=stale,
                summarise=lambda p: f"Archive stale item: {p['title']}",
                diff_of=lambda p: {k: p[k] for k in (
                    "item_id", "title", "path", "last_accessed_at", "created_at", "file_hash",
                )},
            )
        )
    if gaps:
        batches.append(
            _batch_and_propose(
                engine,
                user_id=user_id,
                now=reference,
                detector="gaps",
                action_type="kb_gap_note",
                proposals=gaps,
                summarise=lambda p: str(p["title"]),
                diff_of=lambda p: {k: p[k] for k in (
                    "topic", "title", "description", "occurrences", "window_days",
                )},
            )
        )

    summary = _summary(detectors, len(batches))
    run_id = _record_run(
        engine,
        user_id=user_id,
        now=reference,
        status="clean" if not batches else "completed",
        detectors=detectors,
        batches=batches,
        summary_md=summary,
    )
    return {
        "run_id": run_id,
        "run_at": reference.isoformat(),
        "skipped": False,
        "reason": None,
        "detectors": detectors,
        "batches_created": batches,
        "counts": {name: len(detectors[name]) for name in DETECTORS},
        "skipped_checks": skipped,
        "summary_md": summary,
    }


__all__ = [
    "BACKLOG_THRESHOLD",
    "CHROMA_COLLECTION_NAME",
    "DETECTORS",
    "DUPLICATE_THRESHOLD",
    "GAP_MIN_OCCURRENCES",
    "GAP_SCORE_THRESHOLD",
    "CuratorError",
    "SimilarityFn",
    "chroma_similarity_fn",
    "run_curation",
    "stale_months",
]
