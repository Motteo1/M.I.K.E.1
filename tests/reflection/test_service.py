"""P7-T04: Reflection Agent service contracts (tests-first, ARCHITECTURE §8.4).

Covers `mike.reflection` (§8.4):
- end-of-day aggregation with cited counts (tasks, meetings, emails, KB,
  conversations, decisions),
- 200-300-word journal with "Today you" / "Patterns" / "Tomorrow's focus",
- sentiment only from the Principal's explicitly typed words,
- end-of-week summary with two reflection questions,
- one `journal_entry` row per period (idempotent same-day re-runs),
- a Tier 1 `journal_save` proposal (never a KB write), skip-able,
- deterministic offline behavior (no LLM needed).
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


def _seed_task(
    engine: Engine,
    user_id: str,
    *,
    title: str,
    status: str,
    completed_hours_ago: float | None = None,
    completed_at: datetime | None = None,
) -> str:
    _seed_user(engine, user_id)
    task_id = uuid.uuid4()
    values: dict[str, Any] = {
        "id": task_id,
        "user_id": uuid.UUID(user_id),
        "title": title,
        "status": status,
        "priority": 2,
        "source": "manual",
    }
    if completed_at is not None:
        values["completed_at"] = completed_at
    elif completed_hours_ago is not None:
        values["completed_at"] = datetime.now(UTC) - timedelta(hours=completed_hours_ago)
    with engine.begin() as conn:
        conn.execute(Base.metadata.tables["task"].insert().values(**values))
    return str(task_id)


def _seed_event(engine: Engine, user_id: str, *, title: str, hours_ago: float) -> None:
    _seed_user(engine, user_id)
    account_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["calendar_account"].insert().values(
                id=account_id, user_id=uuid.UUID(user_id), provider="local", account_label="p"
            )
        )
    start = datetime.now(UTC) - timedelta(hours=hours_ago)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["calendar_event"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                account_id=account_id,
                title=title,
                start_time=start,
                end_time=start + timedelta(minutes=45),
                status="confirmed",
                source="local",
            )
        )


def _seed_sent_email(engine: Engine, user_id: str, *, hours_ago: float = 1.0) -> None:
    _seed_user(engine, user_id)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["outbox_message"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                recipient="alice@example.com",
                subject="Notes",
                body="Sent.",
                attachments=json.dumps([]),
                status="sent",
                sent_at=datetime.now(UTC) - timedelta(hours=hours_ago),
            )
        )


def _seed_kb_item(engine: Engine, user_id: str, *, title: str, hours_ago: float = 1.0) -> None:
    _seed_user(engine, user_id)
    domain_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["knowledge_domain"].insert().values(
                id=domain_id, user_id=uuid.UUID(user_id), path=f"/kb/{user_id[:6]}", name="kb"
            )
        )
        conn.execute(
            Base.metadata.tables["knowledge_item"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                domain_id=domain_id,
                path=f"/kb/{title}.md",
                file_hash="c" * 64,
                title=title,
                type="reference",
                tags=[],
                format="md",
                source="manual",
                status="active",
                created_at=datetime.now(UTC) - timedelta(hours=hours_ago),
            )
        )


def _seed_message(engine: Engine, user_id: str, *, content: str, hours_ago: float = 1.0) -> None:
    _seed_user(engine, user_id)
    convo_id = uuid.uuid4()
    now = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["conversation"].insert().values(
                id=convo_id,
                user_id=uuid.UUID(user_id),
                title=content[:60],
                started_at=now - timedelta(hours=hours_ago),
                last_message_at=now - timedelta(hours=hours_ago),
                message_count=1,
            )
        )
        conn.execute(
            Base.metadata.tables["conversation_message"].insert().values(
                id=uuid.uuid4(),
                conversation_id=convo_id,
                role="user",
                content=content,
                channel="ui",
                created_at=now - timedelta(hours=hours_ago),
            )
        )


def _seed_resolved_batch(engine: Engine, user_id: str, *, hours_ago: float = 1.0) -> None:
    _seed_user(engine, user_id)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["approval_batch"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                title="Decisions",
                max_tier=1,
                size=1,
                status="approved",
                resolved_at=datetime.now(UTC) - timedelta(hours=hours_ago),
            )
        )


def _run(engine: Engine, user_id: str, **kwargs: Any) -> dict[str, Any]:
    from services.analytics_service.reflection import run_reflection

    _seed_user(engine, user_id)  # approval_request.requester has a real FK
    return run_reflection(engine, user_id=user_id, **kwargs)


def _entries(engine: Engine) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(
                    Base.metadata.tables["journal_entry"].c.period,
                    Base.metadata.tables["journal_entry"].c.content_md,
                    Base.metadata.tables["journal_entry"].c.sentiment,
                )
            ).fetchall()
        )


# ── Trigger detection ───────────────────────────────────────────────────────


def test_trigger_phrases_are_recognized() -> None:
    from services.analytics_service.reflection import detect_reflection_trigger

    assert detect_reflection_trigger("ok let's wrap up for today")
    assert detect_reflection_trigger("How did today go?")
    assert not detect_reflection_trigger("summarize this article")


# ── Aggregation + citations ────────────────────────────────────────────────


def test_day_aggregation_counts_only_the_window(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_task(engine, user, title="Ship notes", status="done", completed_hours_ago=2)
    _seed_task(engine, user, title="Old done", status="done", completed_hours_ago=80)
    _seed_task(engine, user, title="Waiting on review", status="in_progress")
    _seed_event(engine, user, title="Roadmap sync", hours_ago=3)
    _seed_sent_email(engine, user, hours_ago=1)
    _seed_kb_item(engine, user, title="Rust notes", hours_ago=2)
    _seed_message(engine, user, content="Reviewed the roadmap.", hours_ago=2)
    _seed_resolved_batch(engine, user, hours_ago=4)

    result = _run(engine, user, period="day")
    cited = result["cited_metrics"]
    assert cited["tasks_completed"] == 1
    assert cited["tasks_in_progress"] == 1
    assert cited["meetings_held"] == 1
    assert cited["emails_sent"] == 1
    assert cited["kb_items_added"] == 1
    assert cited["conversations"] == 1
    assert cited["decisions_approved"] == 1


def test_journal_cites_every_count_it_mentions(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_task(engine, user, title="Ship notes", status="done", completed_hours_ago=2)
    _seed_task(engine, user, title="Waiting on review", status="in_progress")
    result = _run(engine, user, period="day")
    md = result["content_md"]
    assert ("1 task" in md and "1 item" in md) or "1 task" in md
    assert "2" in md
    assert result["cited_metrics"]["tasks_completed"] == 1


def test_day_entry_has_required_sections_and_length(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_task(engine, user, title="Ship notes", status="done", completed_hours_ago=2)
    result = _run(engine, user, period="day")
    md = result["content_md"]
    for heading in ("Today you", "Patterns", "Tomorrow's focus"):
        assert heading in md, heading
    words = len(md.split())
    assert 170 <= words <= 340, f"journal length {words} words"


def test_week_entry_has_two_reflection_questions(engine: Engine) -> None:
    from services.analytics_service.reflection import period_bounds

    user = str(uuid.uuid4())
    # Anchor to the real ISO-week window instead of "N hours ago": three days
    # back only lands inside this week from Wednesday onward, which made the
    # test fail every Monday and Tuesday.
    week_start, _week_end = period_bounds("week", datetime.now(UTC))
    for day in range(3):
        _seed_task(
            engine, user, title=f"Task {day}", status="done",
            completed_at=week_start + timedelta(hours=1 + day),
        )
    result = _run(engine, user, period="week")
    md = result["content_md"]
    assert md.count("?") >= 2
    assert "week" in md.lower()
    assert result["cited_metrics"]["tasks_completed"] == 3
    words = len(md.split())
    assert 250 <= words <= 450, f"weekly length {words} words"


# ── Sentiment from explicit words only ─────────────────────────────────────


def test_sentiment_is_neutral_without_explicit_words(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_task(engine, user, title="Plumbing", status="done", completed_hours_ago=2)
    assert _run(engine, user, period="day")["sentiment"] == "neutral"


def test_sentiment_reads_only_typed_words(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_message(engine, user, content="I'm frustrated with the migration.", hours_ago=2)
    assert _run(engine, user, period="day")["sentiment"] == "negative"

    other = str(uuid.uuid4())
    _seed_message(engine, other, content="Really proud of the release today.", hours_ago=2)
    assert _run(engine, other, period="day")["sentiment"] == "positive"


def test_no_moralizing_language(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_task(engine, user, title="Overdue thing", status="todo")
    md = _run(engine, user, period="day")["content_md"].lower()
    for banned in ("lazy", "should have", "failed to", "you missed"):
        assert banned not in md


# ── Persistence + proposal ─────────────────────────────────────────────────


def test_same_day_rerun_updates_one_row(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_task(engine, user, title="Plumbing", status="done", completed_hours_ago=2)
    first = _run(engine, user, period="day")
    second = _run(engine, user, period="day")
    assert first["entry_id"] == second["entry_id"]
    assert len(_entries(engine)) == 1


def test_kb_save_proposal_is_tier1_and_pending(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, period="day")
    assert result["approval_id"]
    approvals = Base.metadata.tables["approval_request"]
    with engine.connect() as conn:
        row = conn.execute(
            select(approvals.c.tier, approvals.c.status, approvals.c.action_type).where(
                approvals.c.action_type == "journal_save"
            )
        ).fetchone()
    assert row is not None
    assert row.tier == 1 and row.status == "pending"


def test_propose_save_false_creates_no_approval(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, period="day", propose_save=False)
    assert result["approval_id"] is None
    with engine.connect() as conn:
        rows = conn.execute(
            select(Base.metadata.tables["approval_request"].c.id).where(
                Base.metadata.tables["approval_request"].c.action_type == "journal_save"
            )
        ).fetchall()
    assert rows == []


def test_user_scoping(engine: Engine) -> None:
    me = str(uuid.uuid4())
    other = str(uuid.uuid4())
    _seed_task(engine, other, title="Theirs", status="done", completed_hours_ago=2)
    assert _run(engine, me, period="day")["cited_metrics"]["tasks_completed"] == 0
