"""P7-T03: Knowledge Curator service contracts (tests-first, ARCHITECTURE §8.3).

Four detectors over local data only:
- duplicates: similarity pairs > 0.92, merge into the NEWER item with the union
  of tags; never across different `type`s,
- stale: inactive `last_accessed_at` older than `MIKE_KB_STALE_MONTHS` (6),
  archive proposal only; Principal-created items newer than 90 days protected,
- orphans: `file_hash` with no file on disk — alert only, never a file op,
- gaps: repeated low-relevance questions (≥3 in 30 days) → "note we should
  have" stub.

Proposals group into ONE approval_batch per detector category; a clean detector
creates no batch; a fully clean run logs to audit and exits without batches.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from mike_common.db import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


# ── Helpers ──────────────────────────────────────────────────────────────────


def _seed_user(engine: Engine, user_id: str) -> None:
    from contextlib import suppress

    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, suppress(IntegrityError):
        conn.execute(
            Base.metadata.tables["user"].insert().values(
                id=uuid.UUID(user_id),
                username=f"u{user_id[:8]}",
                password_hash="h",
                role="user",
            )
        )


def _seed_item(
    engine: Engine,
    user_id: str,
    *,
    title: str,
    path: str,
    item_type: str = "reference",
    tags: list[str] | None = None,
    last_accessed_days_ago: int | None = 10,
    created_days_ago: int = 10,
    source: str = "upload",
    status: str = "active",
) -> str:
    _seed_user(engine, user_id)
    domain_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["knowledge_domain"].insert().values(
                id=domain_id,
                user_id=uuid.UUID(user_id),
                path=f"/kb/{user_id[:6]}/{domain_id.hex[:8]}",
                name="kb",
            )
        )
    item_id = uuid.uuid4()
    now = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["knowledge_item"].insert().values(
                id=item_id,
                user_id=uuid.UUID(user_id),
                domain_id=domain_id,
                path=path,
                file_hash="a" * 63 + "1",
                title=title,
                type=item_type,
                tags=tags or [],
                format="md",
                source=source,
                status=status,
                created_at=now - timedelta(days=created_days_ago),
                last_accessed_at=(
                    now - timedelta(days=last_accessed_days_ago)
                    if last_accessed_days_ago is not None
                    else None
                ),
            )
        )
    return str(item_id)


def _seed_audit_query(engine: Engine, user_id: str, *, query: str, score: float) -> None:
    _seed_user(engine, user_id)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["audit_log"].insert().values(
                id=uuid.uuid4(),
                timestamp=datetime.now(UTC) - timedelta(days=1),
                actor="knowledge_bank",
                actor_type="service",
                action="kb.search",
                target="knowledge_bank",
                **{"metadata": {"user_id": user_id, "query": query, "score": score}},
                result="success",
            )
        )


def _batches(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                Base.metadata.tables["approval_batch"].c.id,
                Base.metadata.tables["approval_batch"].c.title,
                Base.metadata.tables["approval_batch"].c.max_tier,
            )
        ).fetchall()
    return list(rows)


def _proposals(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                Base.metadata.tables["approval_request"].c.action_type,
                Base.metadata.tables["approval_request"].c.tier,
                Base.metadata.tables["approval_request"].c.diff,
            )
        ).fetchall()
    return list(rows)


def _run(engine: Engine, user_id: str, **kwargs: Any) -> dict[str, Any]:
    from services.knowledge_bank.curator import run_curation

    return run_curation(engine, user_id=user_id, **kwargs)


# ── Duplicates ───────────────────────────────────────────────────────────────


def test_duplicates_merge_into_newer_item_with_union_of_tags(engine: Engine) -> None:
    user = str(uuid.uuid4())
    older = _seed_item(
        engine, user, title="Pricing notes", path="/kb/pricing-old.md",
        tags=["pricing"], created_days_ago=400,
    )
    newer = _seed_item(
        engine, user, title="Pricing notes v2", path="/kb/pricing-new.md",
        tags=["sales"], created_days_ago=30,
    )

    def similarity(items: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        return [(older, newer, 0.97)]

    result = _run(engine, user, similarity_fn=similarity)
    dupes = result["detectors"]["duplicates"]
    assert len(dupes) == 1
    proposal = dupes[0]
    assert proposal["survivor_id"] == newer
    assert proposal["archived_id"] == older
    assert set(proposal["tags"]) == {"pricing", "sales"}
    assert proposal["survivor_path"] == "/kb/pricing-new.md"
    assert proposal["similarity"] == 0.97

    rows = _proposals(engine)
    assert any(r.action_type == "kb_duplicate_merge" and r.tier == 1 for r in rows)
    diff = json.loads(next(r.diff for r in rows if r.action_type == "kb_duplicate_merge"))
    assert diff["survivor_path"] == "/kb/pricing-new.md"


def test_duplicates_never_cross_item_types(engine: Engine) -> None:
    """T10 pre-filter: the seam only sees same-type groups, so a cross-type
    pair can never even be proposed (singleton types are not sent at all)."""
    user = str(uuid.uuid4())
    _seed_item(engine, user, title="Idea", path="/kb/idea.md", item_type="idea")
    _seed_item(engine, user, title="Reference", path="/kb/ref.md", item_type="reference")
    seen: list[list[dict[str, Any]]] = []

    def similarity(items: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        seen.append(items)
        return []

    result = _run(engine, user, similarity_fn=similarity)
    assert result["detectors"]["duplicates"] == []
    assert seen == [], "single-item type groups must not reach the seam"


def test_duplicates_seam_receives_only_same_type_items(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(engine, user, title="Ref A", path="/kb/ref-a.md", item_type="reference")
    _seed_item(engine, user, title="Ref B", path="/kb/ref-b.md", item_type="reference")
    _seed_item(engine, user, title="Idea A", path="/kb/idea-a.md", item_type="idea")
    _seed_item(engine, user, title="Idea B", path="/kb/idea-b.md", item_type="idea")
    seen: list[list[dict[str, Any]]] = []

    def similarity(items: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        seen.append(items)
        return []

    _run(engine, user, similarity_fn=similarity)
    assert len(seen) == 2, "one seam call per populated type"
    assert {len(group) for group in seen} == {2}
    for group in seen:
        assert len({item["type"] for item in group}) == 1


def test_duplicates_below_threshold_are_ignored(engine: Engine) -> None:
    user = str(uuid.uuid4())
    a = _seed_item(engine, user, title="A", path="/kb/a.md")
    b = _seed_item(engine, user, title="B", path="/kb/b.md")

    def similarity(items: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        return [(a, b, 0.90)]

    assert _run(engine, user, similarity_fn=similarity)["detectors"]["duplicates"] == []


# ── Stale ────────────────────────────────────────────────────────────────────


def test_stale_items_get_archive_proposals_with_evidence(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(
        engine, user, title="Old vendor", path="/kb/old.md",
        last_accessed_days_ago=200, created_days_ago=400, source="upload",
    )
    result = _run(engine, user)
    stale = result["detectors"]["stale"]
    assert len(stale) == 1
    assert stale[0]["archive"] is True
    assert stale[0]["last_accessed_at"]
    rows = _proposals(engine)
    assert any(r.action_type == "kb_archive" and r.tier == 1 for r in rows)


def test_user_curated_items_newer_than_90_days_are_protected(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(
        engine, user, title="Fresh manual", path="/kb/fresh.md",
        last_accessed_days_ago=200, created_days_ago=10, source="manual",
    )
    result = _run(engine, user)
    assert result["detectors"]["stale"] == []
    assert any(
        s["reason"] == "user_curated_protected" for s in result["skipped_checks"]
    )


def test_stale_months_is_configurable(engine: Engine, monkeypatch: Any) -> None:
    monkeypatch.setenv("MIKE_KB_STALE_MONTHS", "12")
    user = str(uuid.uuid4())
    _seed_item(
        engine, user, title="Six months", path="/kb/six.md",
        last_accessed_days_ago=200, created_days_ago=300,
    )
    assert _run(engine, user)["detectors"]["stale"] == []


# ── Orphans ──────────────────────────────────────────────────────────────────


def test_orphans_are_alert_only(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(engine, user, title="Ghost", path="/kb/ghost.md")
    before = len(_proposals(engine))
    result = _run(engine, user, file_exists_fn=lambda path: False)
    assert len(result["detectors"]["orphans"]) == 1
    assert result["detectors"]["orphans"][0]["alert_only"] is True
    assert len(_proposals(engine)) == before  # never a file op on an orphan


def test_orphan_detection_uses_the_injected_filesystem(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(engine, user, title="Present", path="/kb/present.md")
    seen: list[str] = []

    def exists(path: str) -> bool:
        seen.append(path)
        return True

    assert _run(engine, user, file_exists_fn=exists)["detectors"]["orphans"] == []
    assert seen == ["/kb/present.md"]


# ── Gaps ─────────────────────────────────────────────────────────────────────


def test_gaps_need_three_repeated_low_relevance_questions(engine: Engine) -> None:
    user = str(uuid.uuid4())
    for _ in range(3):
        _seed_audit_query(engine, user, query="How do I rotate the TLS certs?", score=0.3)
    result = _run(engine, user)
    gaps = result["detectors"]["gaps"]
    assert len(gaps) == 1
    assert "rotate the tls certs" in gaps[0]["title"].lower()
    assert gaps[0]["occurrences"] == 3
    rows = _proposals(engine)
    assert any(r.action_type == "kb_gap_note" and r.tier == 1 for r in rows)


def test_two_occurrences_or_high_relevance_do_not_make_a_gap(engine: Engine) -> None:
    user = str(uuid.uuid4())
    for _ in range(2):
        _seed_audit_query(engine, user, query="where is the runbook", score=0.2)
    for _ in range(3):
        _seed_audit_query(engine, user, query="what is the backup key", score=0.9)
    assert _run(engine, user)["detectors"]["gaps"] == []


# ── Batching, runs, audit ───────────────────────────────────────────────────


def test_one_batch_per_detector_category(engine: Engine) -> None:
    user = str(uuid.uuid4())
    a = _seed_item(engine, user, title="A", path="/kb/a.md")
    b = _seed_item(engine, user, title="B", path="/kb/b.md")
    _seed_item(
        engine, user, title="Old", path="/kb/old.md",
        last_accessed_days_ago=200, created_days_ago=400,
    )
    for _ in range(3):
        _seed_audit_query(engine, user, query="how to export metrics", score=0.1)

    result = _run(engine, user, similarity_fn=lambda items: [(a, b, 0.95)])
    detectors = {b["detector"] for b in result["batches_created"]}
    assert detectors == {"duplicates", "stale", "gaps"}
    assert len(_batches(engine)) == 3


def test_clean_run_creates_no_batch_but_is_audited(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(engine, user, title="Healthy", path="/kb/healthy.md")
    result = _run(engine, user, file_exists_fn=lambda path: True)
    assert result["batches_created"] == []
    assert _batches(engine) == []
    assert "No issues found" in result["summary_md"]

    with engine.connect() as conn:
        rows = conn.execute(
            select(Base.metadata.tables["audit_log"].c.action).where(
                Base.metadata.tables["audit_log"].c.action == "kb_curator.run"
            )
        ).fetchall()
    assert rows


def test_run_row_persists_the_weekly_report(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(
        engine, user, title="Old", path="/kb/old.md",
        last_accessed_days_ago=200, created_days_ago=400,
    )
    result = _run(engine, user)
    with engine.connect() as conn:
        row = conn.execute(
            select(
                Base.metadata.tables["kb_curation_run"].c.status,
                Base.metadata.tables["kb_curation_run"].c.report_json,
            )
        ).fetchone()
    assert row is not None
    assert row.status in ("completed", "clean")
    report = json.loads(row.report_json)
    assert set(report["detectors"]) == {"duplicates", "stale", "orphans", "gaps"}
    assert result["run_id"]


def test_user_scoping(engine: Engine) -> None:
    mine = str(uuid.uuid4())
    other = str(uuid.uuid4())
    _seed_item(
        engine, other, title="Other", path="/kb/other.md",
        last_accessed_days_ago=200, created_days_ago=400,
    )
    assert _run(engine, mine)["detectors"]["stale"] == []


def test_auto_mode_skips_below_fifty_new_items(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_item(engine, user, title="New", path="/kb/new.md", created_days_ago=1)
    result = _run(engine, user, auto=True)
    assert result["skipped"] is True
    assert result["reason"] == "insufficient_new_items"
