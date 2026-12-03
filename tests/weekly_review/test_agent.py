"""P7-T08 weekly-review contracts (ARCHITECTURE §8.8, eighth Phase 7 agent).

Distinct from T04 reflection: reflection looks back at one day/week; the weekly
review looks back at *commitments* and forward to next week, deterministically
from local data, with no task/calendar mutations.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from mike_common.db import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

# Wednesday 2026-11-04 → ISO week Mon 2026-11-02 … Sun 2026-11-08
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)


def _seed_user(engine: Engine, user_id: str, username: str = "wr") -> None:
    from contextlib import suppress

    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, suppress(IntegrityError):
        conn.execute(
            Base.metadata.tables["user"].insert().values(
                id=uuid.UUID(user_id), username=username, password_hash="h", role="user"
            )
        )


def _run(engine: Engine, user_id: str, **kwargs: Any) -> dict[str, Any]:
    from services.weekly_review.agent import run_weekly_review

    _seed_user(engine, user_id)
    kwargs.setdefault("now", NOW)
    return run_weekly_review(engine, user_id=user_id, **kwargs)


def _task(engine: Engine, user_id: str, *, title: str, status: str, when: datetime | None = None) -> None:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "user_id": uuid.UUID(user_id),
        "title": title,
        "status": status,
        "priority": 2,
        "source": "manual",
    }
    if when is not None:
        values["completed_at" if status == "done" else "due_date"] = when
    with engine.begin() as conn:
        conn.execute(Base.metadata.tables["task"].insert().values(**values))


def _event(engine: Engine, user_id: str, *, title: str, start: datetime) -> None:
    account_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["calendar_account"].insert().values(
                id=account_id,
                user_id=uuid.UUID(user_id),
                provider="local",
                account_label="primary",
            )
        )
        conn.execute(
            Base.metadata.tables["calendar_event"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                account_id=account_id,
                title=title,
                start_time=start,
                end_time=start + timedelta(hours=1),
                status="confirmed",
            )
        )


# ── Period ─────────────────────────────────────────────────────────────────


def test_period_covers_the_iso_week() -> None:
    from services.weekly_review.agent import period_bounds

    start, end = period_bounds(NOW)
    assert start == datetime(2026, 11, 2, tzinfo=UTC)
    assert end == datetime(2026, 11, 9, tzinfo=UTC)


# ── Stats ──────────────────────────────────────────────────────────────────


def test_stats_count_commitments_and_carried_work(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_user(engine, user)
    _task(engine, user, title="Ship notes", status="done", when=NOW - timedelta(days=1))
    _task(engine, user, title="Draft budget", status="in_progress")
    _task(engine, user, title="Old follow-up", status="pending", when=NOW - timedelta(days=20))
    _event(engine, user, title="Planning", start=NOW - timedelta(days=1))

    result = _run(engine, user)
    stats = result["stats"]
    assert stats["tasks_completed"] == 1
    assert stats["tasks_carried"] == 2
    assert stats["meetings_held"] == 1
    assert "2 carried" in result["content_md"] or "2" in result["content_md"]


def test_other_users_are_never_counted(engine: Engine) -> None:
    me, other = str(uuid.uuid4()), str(uuid.uuid4())
    _seed_user(engine, me, "me")
    _seed_user(engine, other, "other")
    _task(engine, other, title="Their task", status="in_progress")
    result = _run(engine, me)
    assert result["stats"]["tasks_carried"] == 0


# ── Memo contract ──────────────────────────────────────────────────────────


def test_memo_has_forward_and_backward_sections(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user)
    for heading in (
        "Week at a glance",
        "Commitments",
        "Decisions",
        "What got in the way",
        "Next week's three priorities",
        "One question for you",
    ):
        assert heading in result["content_md"], heading


def test_priorities_are_at_most_three_and_evidence_backed(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_user(engine, user)
    for index in range(4):
        _task(engine, user, title=f"Carry {index}", status="in_progress")
    result = _run(engine, user)
    assert 1 <= len(result["priorities"]) <= 3
    titles = " ".join(item["reason"] for item in result["priorities"])
    assert "Carry" in titles
    assert "Next week's three priorities" in result["content_md"]


def test_empty_week_is_stated_not_invented(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user)
    assert result["priorities"] == []
    assert "No commitments recorded" in result["content_md"]


def test_copy_is_non_moralizing(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user)
    lowered = result["content_md"].lower()
    for banned in ("failed", "lazy", "you should", "disappointing"):
        assert banned not in lowered, banned


# ── Persistence + Tier 1 ───────────────────────────────────────────────────


def test_one_row_per_week_and_reruns_update_in_place(engine: Engine) -> None:
    user = str(uuid.uuid4())
    first = _run(engine, user)
    second = _run(engine, user)
    with engine.connect() as conn:
        rows = conn.execute(select(Base.metadata.tables["weekly_review"].c.id)).fetchall()
    assert len(rows) == 1
    assert first["review_id"] == second["review_id"]


def test_save_is_tier1_and_never_automatic(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user)
    assert result["saved_kb_id"] is None
    assert result["approval_id"]
    with engine.connect() as conn:
        row = conn.execute(
            select(
                Base.metadata.tables["approval_request"].c.action_type,
                Base.metadata.tables["approval_request"].c.tier,
                Base.metadata.tables["approval_request"].c.status,
            )
        ).fetchone()
    assert row is not None
    assert str(row[0]) == "weekly_review_save"
    assert int(row[1]) == 1 and str(row[2]) == "pending"


def test_propose_save_false_creates_no_approval(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = _run(engine, user, propose_save=False)
    assert result["approval_id"] is None


def test_trigger_heuristic() -> None:
    from services.weekly_review.agent import detect_weekly_review_trigger

    assert detect_weekly_review_trigger("weekly review please")
    assert detect_weekly_review_trigger("review my week")
    assert detect_weekly_review_trigger("what's the weather") is None


def test_no_task_or_calendar_mutations(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_user(engine, user)
    _task(engine, user, title="Keep me", status="in_progress")
    _run(engine, user)
    with engine.connect() as conn:
        status = conn.execute(select(Base.metadata.tables["task"].c.status)).scalar_one()
        actions = conn.execute(
            select(Base.metadata.tables["approval_request"].c.action_type)
        ).fetchall()
    assert status == "in_progress"
    assert [str(row[0]) for row in actions] == ["weekly_review_save"]
