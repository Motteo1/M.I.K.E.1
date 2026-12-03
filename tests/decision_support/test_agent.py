"""P7-T06 decision-support contract tests (tests-first, ARCHITECTURE §8.6)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from mike_common.db import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


def _seed_user(engine: Engine, user_id: str, username: str = "alice") -> None:
    from contextlib import suppress

    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, suppress(IntegrityError):
        conn.execute(
            Base.metadata.tables["user"].insert().values(
                id=uuid.UUID(user_id),
                username=username,
                password_hash="h",
                role="user",
            )
        )


def _seed_kb(
    engine: Engine,
    user_id: str,
    *,
    title: str,
    path: str,
    item_type: str = "reference",
    tags: list[str] | None = None,
) -> None:
    domain_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["knowledge_domain"].insert().values(
                id=domain_id,
                user_id=uuid.UUID(user_id),
                path=f"/kb/{domain_id.hex[:8]}",
                name="kb",
            )
        )
        conn.execute(
            Base.metadata.tables["knowledge_item"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                domain_id=domain_id,
                path=path,
                file_hash="e" * 64,
                title=title,
                tags=tags or [],
                type=item_type,
                format="md",
                source="manual",
                status="active",
            )
        )


def _run(engine: Engine, user_id: str, question: str, **kwargs: Any) -> dict[str, Any]:
    from services.decision_support.agent import run_decision_support

    _seed_user(engine, user_id)
    return run_decision_support(engine, user_id=user_id, question=question, **kwargs)


# ── Options ────────────────────────────────────────────────────────────────


def test_explicit_options_are_preserved(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(
        engine,
        user,
        "Decision: Postgres vs SQLite for the local store",
        options=["Postgres", "SQLite"],
    )
    assert result["options"] == ["Postgres", "SQLite"]


def test_options_are_extracted_from_versus(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    assert len(result["options"]) == 2
    assert any("postgres" in option.lower() for option in result["options"])
    assert any("sqlite" in option.lower() for option in result["options"])


def test_should_i_question_yields_a_do_and_do_not_option(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Should I buy a standing desk?")
    assert len(result["options"]) >= 2
    assert any("standing desk" in option.lower() for option in result["options"])


# ── Evidence: four sources ─────────────────────────────────────────────────


def test_kb_evidence_and_prior_decisions(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_kb(engine, user, title="Postgres vs SQLite notes", path="/kb/postgres-sqlite.md")
    _seed_kb(
        engine,
        user,
        title="Chose SQLite for the local cache",
        path="/kb/decisions/sqlite-cache.md",
        item_type="decision",
    )
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    knowledge = result["evidence"]["knowledge"]
    assert any(ref["path"] == "/kb/postgres-sqlite.md" for ref in knowledge)
    assert any(ref["type"] == "decision" for ref in knowledge)


def test_task_evidence_includes_current_state(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_user(engine, user)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["task"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user),
                title="Migrate the Postgres store",
                status="in_progress",
                priority=2,
                source="manual",
            )
        )
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    tasks = result["evidence"]["tasks"]
    assert tasks and tasks[0]["status"] == "in_progress"
    assert "Migrate the Postgres store" in tasks[0]["title"]


def test_conversation_evidence_and_audit_evidence(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_user(engine, user, username="alice")
    conversation_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["conversation"].insert().values(
                id=conversation_id,
                user_id=uuid.UUID(user),
                title="Postgres or SQLite for the cache",
                message_count=2,
            )
        )
        conn.execute(
            Base.metadata.tables["conversation_message"].insert().values(
                id=uuid.uuid4(),
                conversation_id=conversation_id,
                role="user",
                content="Postgres feels heavy for this box.",
                channel="ui",
            )
        )
        conn.execute(
            Base.metadata.tables["audit_log"].insert().values(
                id=uuid.uuid4(),
                actor="alice",
                actor_type="user",
                action="knowledge.add",
                target="/kb/postgres-sqlite.md",
                result="success",
                metadata={"note": "postgres note"},
            )
        )
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    assert result["evidence"]["conversations"]
    assert any("Postgres" in ref["title"] for ref in result["evidence"]["conversations"])
    assert result["evidence"]["audit"]
    assert all(entry["action"] for entry in result["evidence"]["audit"])


def test_evidence_is_owner_scoped(engine: Engine) -> None:
    me = str(uuid.uuid4())
    other = str(uuid.uuid4())
    _seed_user(engine, me, username="alice")
    _seed_user(engine, other, username="bob")
    _seed_kb(engine, other, title="Postgres for Bob", path="/kb/bob-postgres.md")
    result = _run(engine, me, "Help me decide between Postgres vs SQLite")
    assert all(ref["path"] != "/kb/bob-postgres.md" for ref in result["evidence"]["knowledge"])


def test_gaps_are_stated_when_evidence_is_missing(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    assert result["gaps"]
    assert "No notes in your Knowledge Bank cover this decision" in result["memo_md"]


# ── Memo contract ──────────────────────────────────────────────────────────


def test_memo_has_required_sections(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    for heading in (
        "Decision",
        "Options",
        "What you already know",
        "Gaps",
        "If you want a fresh perspective",
    ):
        assert heading in result["memo_md"], heading


def test_memo_is_non_directive(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    lowered = result["memo_md"].lower()
    for banned in ("you should", "i recommend", "my recommendation", "you must"):
        assert banned not in lowered, banned


def test_perspective_is_optional_and_labelled(engine: Engine) -> None:
    user = str(uuid.uuid4())
    prompts: list[str] = []

    def llm(prompt: str) -> str:
        prompts.append(prompt)
        return "- Option A: simpler operations\n- Option B: better concurrency"

    plain = _run(engine, user, "Help me decide between Postgres vs SQLite")
    assert "LLM perspective, not a recommendation" not in plain["memo_md"]

    with_view = _run(
        engine,
        user,
        "Help me decide between Postgres vs SQLite",
        llm_fn=llm,
        want_perspective=True,
    )
    assert prompts, "the LLM seam should be used when perspective is requested"
    assert "LLM perspective, not a recommendation" in with_view["memo_md"]


def test_no_task_calendar_or_email_proposals(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _run(engine, user, "Help me decide between Postgres vs SQLite")
    with engine.connect() as conn:
        actions = [
            row[0]
            for row in conn.execute(
                select(Base.metadata.tables["approval_request"].c.action_type)
            ).fetchall()
        ]
    assert actions == ["decision_memo_save"], actions


# ── Persistence and Tier 1 ─────────────────────────────────────────────────


def test_session_is_persisted_without_saving(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    with engine.connect() as conn:
        row = conn.execute(
            select(
                Base.metadata.tables["decision_session"].c.memo_md,
                Base.metadata.tables["decision_session"].c.saved_kb_id,
            )
        ).fetchone()
    assert row is not None and row.memo_md == result["memo_md"]
    assert row.saved_kb_id is None
    assert result["saved_kb_id"] is None


def test_save_proposal_is_tier1_pending(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, "Help me decide between Postgres vs SQLite")
    assert result["approval_id"]
    with engine.connect() as conn:
        row = conn.execute(
            select(
                Base.metadata.tables["approval_request"].c.tier,
                Base.metadata.tables["approval_request"].c.status,
            ).where(Base.metadata.tables["approval_request"].c.action_type == "decision_memo_save")
        ).fetchone()
    assert row is not None and row.tier == 1 and row.status == "pending"


def test_propose_save_false_creates_no_approval(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(
        engine, user, "Help me decide between Postgres vs SQLite", propose_save=False
    )
    assert result["approval_id"] is None


def test_trigger_heuristic() -> None:
    from services.decision_support.agent import detect_decision_trigger

    assert detect_decision_trigger("should I buy a new laptop?")
    assert detect_decision_trigger("help me decide between rust and go")
    assert detect_decision_trigger("what are my options for hosting?")
    assert detect_decision_trigger("what's the weather tomorrow") is None
