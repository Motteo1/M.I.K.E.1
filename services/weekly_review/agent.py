"""§8.8 Weekly Review Agent (``mike.weekly_review``, P7-T08).

The eighth runtime agent: a **forward-looking** review of commitments. Unlike
the reflection agent's weekly entry (a backward summary of activity), this one
answers "what did I promise, what happened, and what matters next week?" from
local data only:

- commitments kept vs carried (completed tasks; carried tasks incl. overdue),
- meetings held, notes added, decisions taken,
- what got in the way (overdue carry-over),
- up to three next-week priorities, each backed by a real task/event,
- one question for the Principal.

Deterministic and fully offline. It never mutates tasks, calendar or
priorities; saving the review is a Tier 1 ``weekly_review_save`` proposal.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

_TRIGGERS = ("weekly review", "review my week", "week in review")
_PROFILE = "default_generic"
MAX_PRIORITIES = 3
_CARRIED_STATUSES = ("todo", "pending", "in_progress")


class WeeklyReviewError(Exception):
    """Raised for invalid weekly-review requests."""


def detect_weekly_review_trigger(text: str) -> str | None:
    """Chat keyword heuristic → marker string, or None (§8.8)."""
    cleaned = " ".join(str(text or "").strip().split())
    lowered = cleaned.lower()
    if any(phrase in lowered for phrase in _TRIGGERS):
        return cleaned or None
    return None


def period_bounds(now: datetime) -> tuple[datetime, datetime]:
    """UTC Monday 00:00 → next Monday 00:00 for *now*'s ISO week."""
    reference = now.astimezone(UTC)
    start = datetime(reference.year, reference.month, reference.day, tzinfo=UTC) - timedelta(
        days=reference.weekday()
    )
    return start, start + timedelta(days=7)


def _rows(engine: Engine, table: str, user_id: str) -> list[Any]:
    from sqlalchemy import select

    from mike_common.db import Base

    tbl = Base.metadata.tables[table]
    with engine.connect() as conn:
        return list(
            conn.execute(select(tbl).where(tbl.c.user_id == uuid.UUID(user_id))).mappings()
        )


def _stats_and_items(
    engine: Engine, *, user_id: str, start: datetime, end: datetime
) -> tuple[dict[str, int], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    tasks = _rows(engine, "task", user_id)
    completed = [
        task
        for task in tasks
        if str(task["status"]) == "done"
        and task["completed_at"] is not None
        and start <= _aware(task["completed_at"]) < end
    ]
    carried = [task for task in tasks if str(task["status"]) in _CARRIED_STATUSES]
    overdue = [
        task
        for task in carried
        if task["due_date"] is not None and _aware(task["due_date"]) < end
    ]

    meetings = [
        event
        for event in _rows(engine, "calendar_event", user_id)
        if start <= _aware(event["start_time"]) < end
        and str(event["status"]) not in ("cancelled", "declined")
    ]
    kb_added = [
        item
        for item in _rows(engine, "knowledge_item", user_id)
        if item["created_at"] is not None
        and start <= _aware(item["created_at"]) < end
        and str(item["status"]) == "active"
    ]
    decisions = [
        batch
        for batch in _rows(engine, "approval_batch", user_id)
        if batch["resolved_at"] is not None and start <= _aware(batch["resolved_at"]) < end
    ]

    stats = {
        "tasks_completed": len(completed),
        "tasks_carried": len(carried),
        "tasks_overdue": len(overdue),
        "meetings_held": len(meetings),
        "notes_added": len(kb_added),
        "decisions_taken": len(decisions),
    }
    carried_items = [
        {
            "title": str(task["title"]),
            "status": str(task["status"]),
            "overdue": bool(task["due_date"] is not None and _aware(task["due_date"]) < end),
        }
        for task in carried
    ]
    decision_items = [{"title": str(batch["title"])} for batch in decisions]

    upcoming = [
        event
        for event in _rows(engine, "calendar_event", user_id)
        if end <= _aware(event["start_time"]) < end + timedelta(days=7)
        and str(event["status"]) not in ("cancelled", "declined")
    ]
    priorities: list[dict[str, str]] = []
    for task in sorted(
        carried,
        key=lambda item: (
            item["status"] != "in_progress",
            item["due_date"] is None,
            _aware(item["due_date"]) if item["due_date"] is not None else end,
        ),
    )[:MAX_PRIORITIES]:
        reason = "in progress" if str(task["status"]) == "in_progress" else "carried over"
        priorities.append({"title": str(task["title"]), "reason": reason})
    if len(priorities) < MAX_PRIORITIES:
        for event in upcoming[: MAX_PRIORITIES - len(priorities)]:
            priorities.append(
                {"title": str(event["title"]), "reason": "scheduled next week"}
            )
    return stats, carried_items, decision_items, [str(event["title"]) for event in upcoming]


def _aware(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _memo(
    *,
    start: datetime,
    stats: dict[str, int],
    carried: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    priorities: list[dict[str, str]],
) -> str:
    week = start.strftime("%-d %b %Y") if hasattr(start, "strftime") else str(start)
    lines = [f"# Weekly review — week of {week}", "", "## Week at a glance"]
    lines += [
        f"- Tasks completed: {stats['tasks_completed']}",
        f"- Commitments carried: {stats['tasks_carried']}",
        f"- Meetings held: {stats['meetings_held']}",
        f"- Notes added: {stats['notes_added']}",
        f"- Decisions taken: {stats['decisions_taken']}",
    ]
    lines += ["", "## Commitments"]
    if carried:
        lines.append(f"{stats['tasks_completed']} completed; {stats['tasks_carried']} carried:")
        lines += [f"- {item['title']} ({item['status']})" for item in carried]
    else:
        lines.append(f"{stats['tasks_completed']} completed; nothing carried over.")
    lines += ["", "## Decisions"]
    if decisions:
        lines += [f"- {item['title']}" for item in decisions]
    else:
        lines.append("- No approvals were decided this week.")
    lines += ["", "## What got in the way"]
    if stats["tasks_overdue"]:
        lines.append(
            f"{stats['tasks_overdue']} carried item(s) are past their due date; "
            "they are listed above rather than silently rolled forward."
        )
    else:
        lines.append("- Nothing is recorded as blocked or overdue.")
    lines += ["", "## Next week's three priorities"]
    if priorities:
        lines += [
            f"{index}. {item['reason']}"
            for index, item in enumerate(priorities, start=1)
        ]
    else:
        lines.append(
            "- No commitments recorded for next week — there are no carried tasks or "
            "scheduled events to draw on."
        )
    lines += ["", "## One question for you"]
    lines.append(
        "- Which carried item matters most next week?"
        if carried
        else "- What would make next week feel complete?"
    )
    lines += [
        "",
        (
            "Every figure above comes from your own tasks, calendar, notes and approvals. "
            "The review describes; it does not judge or change anything."
        ),
    ]
    return "\n".join(lines)


def _propose_save(
    engine: Engine, *, user_id: str, review_id: uuid.UUID, start: datetime, now: datetime
) -> uuid.UUID:
    from mike_common.approval.engine import ApprovalEngine
    from mike_common.db import Base

    tier_result = ApprovalEngine().evaluate(
        "weekly_review_save",
        risk_score=0.1,
        urgency_score=0.1,
        scope_score=0.1,
        profile=_PROFILE,
        user_id=user_id,
    )
    approval_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["approval_request"].insert().values(
                id=approval_id,
                requester=uuid.UUID(user_id),
                actor_service="weekly_review",
                action_type="weekly_review_save",
                summary=f"Save weekly review for week of {start.date().isoformat()}",
                diff=json.dumps(
                    {"review_id": str(review_id), "week_start": start.isoformat()},
                    sort_keys=True,
                ),
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.1,
                scope_score=0.1,
                tier=int(tier_result.tier),
                tier_reasoning=f"{tier_result.reasoning}; weekly review save proposal",
                context_profile=_PROFILE,
                expires_at=now + timedelta(days=7),
                status="pending",
            )
        )
    return approval_id


def _upsert(
    engine: Engine,
    *,
    user_id: str,
    start: datetime,
    end: datetime,
    content_md: str,
    stats: dict[str, int],
    now: datetime,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    from sqlalchemy import select

    from mike_common.db import Base

    table = Base.metadata.tables["weekly_review"]
    with engine.connect() as conn:
        existing = conn.execute(
            select(table.c.id, table.c.approval_id).where(
                table.c.user_id == uuid.UUID(user_id), table.c.week_start == start
            )
        ).fetchone()
    if existing is not None:
        review_id, approval_id = existing
        with engine.begin() as conn:
            conn.execute(
                table.update()
                .where(table.c.id == review_id)
                .values(
                    week_end=end,
                    content_md=content_md,
                    stats=stats,
                    updated_at=now,
                )
            )
        return uuid.UUID(str(review_id)), (
            uuid.UUID(str(approval_id)) if approval_id else None
        )
    review_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            table.insert().values(
                id=review_id,
                user_id=uuid.UUID(user_id),
                week_start=start,
                week_end=end,
                content_md=content_md,
                stats=stats,
                created_at=now,
                updated_at=now,
            )
        )
    return review_id, None


def run_weekly_review(
    engine: Engine,
    *,
    user_id: str,
    now: datetime | None = None,
    propose_save: bool = True,
) -> dict[str, Any]:
    """Compose (or refresh) this week's review, persist it, propose the save."""
    reference = now or datetime.now(UTC)
    start, end = period_bounds(reference)
    stats, carried, decisions, _upcoming = _stats_and_items(
        engine, user_id=user_id, start=start, end=end
    )
    priorities = [
        {"title": item["title"], "reason": f"{item['title']} — {item['status']}"}
        for item in carried
    ][:MAX_PRIORITIES]
    content_md = _memo(
        start=start,
        stats=stats,
        carried=carried,
        decisions=decisions,
        priorities=priorities,
    )
    review_id, existing_approval = _upsert(
        engine,
        user_id=user_id,
        start=start,
        end=end,
        content_md=content_md,
        stats=stats,
        now=reference,
    )
    approval_id: uuid.UUID | None = existing_approval
    if propose_save and approval_id is None:
        approval_id = _propose_save(
            engine, user_id=user_id, review_id=review_id, start=start, now=reference
        )
        from mike_common.db import Base

        with engine.begin() as conn:
            conn.execute(
                Base.metadata.tables["weekly_review"]
                .update()
                .where(Base.metadata.tables["weekly_review"].c.id == review_id)
                .values(approval_id=approval_id)
            )
    return {
        "review_id": str(review_id),
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "content_md": content_md,
        "stats": stats,
        "priorities": priorities,
        "saved_kb_id": None,
        "approval_id": str(approval_id) if approval_id else None,
    }


__all__ = [
    "MAX_PRIORITIES",
    "WeeklyReviewError",
    "detect_weekly_review_trigger",
    "period_bounds",
    "run_weekly_review",
]
