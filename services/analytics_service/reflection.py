"""§8.4 Reflection Agent (``mike.reflection``, P7-T04).

Helps the Principal make sense of their time from **local data only**:

- end-of-day entry: "Today you" / "Patterns" / "Tomorrow's focus",
- end-of-week summary: the week in numbers, patterns, and two reflection
  questions,
- every claim cites the underlying metric (``cited_metrics``); nothing is
  inferred beyond observable behaviour, and no emotion is inferred beyond the
  words the Principal actually typed (sentiment heuristic),
- entries are stored in ``journal_entry`` (one per user/period/period-start),
  and saving to the Knowledge Bank is a **Tier 1 ``journal_save`` proposal** —
  the entry is viewable whether or not it is ever approved.

The chat trigger phrase ("let's wrap up", "how did today go") is a deterministic
keyword check (`detect_reflection_trigger`), never an LLM classifier.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

DAY = "day"
WEEK = "week"
PERIODS = (DAY, WEEK)
SENTIMENTS = ("positive", "neutral", "negative")

_TRIGGER_PHRASES = (
    "let's wrap up",
    "lets wrap up",
    "let us wrap up",
    "wrap up the day",
    "how did today go",
    "how was today",
)

_POSITIVE_WORDS = frozenset(
    {"great", "happy", "excited", "proud", "good", "love", "glad", "win", "wins"}
)
_NEGATIVE_WORDS = frozenset(
    {"tired", "frustrated", "annoyed", "upset", "angry", "sad", "stuck", "blocked"}
)

_PROFILE = "default_generic"


def detect_reflection_trigger(text: str) -> bool:
    """Deterministic chat-trigger heuristic (§8.4; no LLM in the chat path)."""
    lowered = " ".join(str(text or "").lower().split())
    return any(phrase in lowered for phrase in _TRIGGER_PHRASES)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def period_bounds(period: str, now: datetime) -> tuple[datetime, datetime]:
    """UTC window for ``day`` (today) or ``week`` (this ISO week, Mon-Sun)."""
    if period not in PERIODS:
        raise ValueError(f"invalid period: {period!r}")
    today = now.astimezone(UTC).date()
    if period == DAY:
        start = datetime(today.year, today.month, today.day, tzinfo=UTC)
        return start, start + timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    start = datetime(monday.year, monday.month, monday.day, tzinfo=UTC)
    return start, start + timedelta(days=7)


# ── Aggregation ─────────────────────────────────────────────────────────────


def aggregate(engine: Engine, *, user_id: str, start: datetime, end: datetime) -> dict[str, Any]:
    """Count the window's observable activity (all local tables)."""
    from mike_common.db import Base

    uid = uuid.UUID(user_id)
    tasks = Base.metadata.tables["task"]
    events = Base.metadata.tables["calendar_event"]
    outbox = Base.metadata.tables["outbox_message"]
    kb_items = Base.metadata.tables["knowledge_item"]
    conversations = Base.metadata.tables["conversation"]
    batches = Base.metadata.tables["approval_batch"]

    with engine.connect() as conn:
        completed = conn.execute(
            select(tasks.c.title, tasks.c.project)
            .where(tasks.c.user_id == uid)
            .where(tasks.c.completed_at >= start)
            .where(tasks.c.completed_at < end)
        ).fetchall()
        in_progress = conn.execute(
            select(tasks.c.title)
            .where(tasks.c.user_id == uid)
            .where(tasks.c.status == "in_progress")
        ).fetchall()
        meetings = conn.execute(
            select(events.c.title)
            .where(events.c.user_id == uid)
            .where(events.c.status == "confirmed")
            .where(events.c.start_time >= start)
            .where(events.c.start_time < end)
        ).fetchall()
        emails = conn.execute(
            select(outbox.c.id)
            .where(outbox.c.user_id == uid)
            .where(outbox.c.status == "sent")
            .where(outbox.c.sent_at >= start)
            .where(outbox.c.sent_at < end)
        ).fetchall()
        kb = conn.execute(
            select(kb_items.c.title, kb_items.c.project)
            .where(kb_items.c.user_id == uid)
            .where(kb_items.c.created_at >= start)
            .where(kb_items.c.created_at < end)
        ).fetchall()
        convos = conn.execute(
            select(conversations.c.id)
            .where(conversations.c.user_id == uid)
            .where(conversations.c.last_message_at >= start)
            .where(conversations.c.last_message_at < end)
        ).fetchall()
        decisions = conn.execute(
            select(batches.c.id)
            .where(batches.c.user_id == uid)
            .where(batches.c.resolved_at >= start)
            .where(batches.c.resolved_at < end)
        ).fetchall()

    projects = sorted({str(row[1]) for row in completed if row[1]})
    return {
        "tasks_completed": len(completed),
        "tasks_in_progress": len(in_progress),
        "meetings_held": len(meetings),
        "emails_sent": len(emails),
        "kb_items_added": len(kb),
        "conversations": len(convos),
        "decisions_approved": len(decisions),
        "completed_titles": [str(row[0]) for row in completed],
        "in_progress_titles": [str(row[0]) for row in in_progress],
        "meeting_titles": [str(row[0]) for row in meetings],
        "projects": projects,
    }


def _sentiment(engine: Engine, *, user_id: str, start: datetime, end: datetime) -> str:
    """Only explicit words the Principal typed in the window count (§8.4)."""
    from mike_common.db import Base

    convos = Base.metadata.tables["conversation"]
    messages = Base.metadata.tables["conversation_message"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(messages.c.content)
            .join(convos, convos.c.id == messages.c.conversation_id)
            .where(convos.c.user_id == uuid.UUID(user_id))
            .where(messages.c.role == "user")
            .where(messages.c.created_at >= start)
            .where(messages.c.created_at < end)
        ).fetchall()
    positive = negative = 0
    for (content,) in rows:
        words = {w.strip(".,!?;:'\"()").lower() for w in str(content).split()}
        positive += len(words & _POSITIVE_WORDS)
        negative += len(words & _NEGATIVE_WORDS)
    if positive > negative:
        return "positive"
    if negative > positive:
        return "negative"
    return "neutral"


# ── Composition ─────────────────────────────────────────────────────────────


def _focus_items(metrics: dict[str, Any]) -> list[str]:
    items = [str(t) for t in metrics["in_progress_titles"][:2]]
    while len(items) < 3:
        items.append(
            [
                "Pick the next smallest step on an open task.",
                "Leave one unscheduled block for follow-ups.",
                "Close the loop on the oldest open thread.",
            ][len(items) % 3]
        )
    return items[:3]


def _compose_day(metrics: dict[str, Any], *, start: datetime, sentiment: str) -> str:
    focus = _focus_items(metrics)
    projects = ", ".join(metrics["projects"]) or "no project tags"
    meetings = "; ".join(metrics["meeting_titles"][:3]) or "none"
    lines = [
        f"# Journal — {start.date().isoformat()}",
        "",
        "## Today you",
        (
            f"You completed {metrics['tasks_completed']} task(s) and kept "
            f"{metrics['tasks_in_progress']} item(s) in progress. The calendar held "
            f"{metrics['meetings_held']} meeting(s) ({meetings}). "
            f"{metrics['emails_sent']} email(s) went out after approval, "
            f"{metrics['kb_items_added']} note(s) reached the Knowledge Bank, and "
            f"{metrics['conversations']} conversation(s) were logged. "
            f"{metrics['decisions_approved']} approval batch(es) were decided."
        ),
        "",
        "## Patterns",
        (
            f"Completed work carried these project tags: {projects}. "
            f"Sentiment reads {sentiment}, based only on words you typed. "
            "That is the raw record of the day; the interpretation stays yours.\n\n"
            f"The record is small but specific: {metrics['tasks_completed']} task(s) "
            f"closed, {metrics['tasks_in_progress']} item(s) still open, "
            f"{metrics['kb_items_added']} note(s) filed. Every line above maps to a row "
            "in your own database, so the counts can be checked directly. No inference "
            "is drawn about how the day felt beyond the words you typed."
        ),
        "",
        "## Tomorrow's focus",
        f"1. {focus[0]}",
        f"2. {focus[1]}",
        f"3. {focus[2]}",
        "",
        (
            "Nothing here changes your task list, calendar or priorities — it is a "
            "reflection, not a plan. Read it as a snapshot of what the numbers show, "
            "and decide yourself which thread deserves tomorrow's attention first."
        ),
    ]
    return "\n".join(lines)


def _compose_week(metrics: dict[str, Any], *, start: datetime, end: datetime, sentiment: str) -> str:
    projects = ", ".join(metrics["projects"]) or "no project tags"
    lines = [
        f"# Weekly reflection — {start.date().isoformat()} to {(end - timedelta(days=1)).date().isoformat()}",
        "",
        "## The week in numbers",
        (
            f"You completed {metrics['tasks_completed']} task(s), with "
            f"{metrics['tasks_in_progress']} still in progress. "
            f"{metrics['meetings_held']} meeting(s) took place, "
            f"{metrics['emails_sent']} email(s) were sent after approval, and "
            f"{metrics['kb_items_added']} note(s) were added to the Knowledge Bank. "
            f"{metrics['conversations']} conversation(s) were logged and "
            f"{metrics['decisions_approved']} approval batch(es) were decided."
        ),
        "",
        "## Patterns",
        (
            f"Project tags attached to completed work: {projects}. "
            f"The Knowledge Bank grew by {metrics['kb_items_added']} note(s) this week. "
            f"Sentiment reads {sentiment}, drawn only from words you typed in "
            "conversations. These are counts, not judgements: a quiet week is "
            "still a week of decisions, reading and follow-ups that leave no row "
            "in a table. The numbers show what was recorded, not what it cost you.\n\n"
            f"Each figure has a source row you can inspect: {metrics['tasks_completed']} "
            "completed tasks (task table), "
            f"{metrics['meetings_held']} meetings (calendar), "
            f"{metrics['emails_sent']} approved sends (outbox), "
            f"{metrics['kb_items_added']} Knowledge Bank additions and "
            f"{metrics['decisions_approved']} decided approval batches. Nothing here "
            "was estimated or extrapolated, and no task, event or priority was changed "
            "to produce this summary."
        ),
        "",
        "## Two questions",
        (
            "Both prompts are open-ended: answer them in your own words if you keep a "
            "separate notebook, or leave them to sit until the next weekly entry."
        ),
        "1. Which of this week's threads is worth carrying into next week, and which can close?",
        "2. What would make next week's record look closer to how you want to spend your time?",
        "",
        (
            "These questions are prompts for your own thinking, not requests to change "
            "anything. No task, calendar entry or priority was modified to produce this "
            "summary; the only pending item is the optional Knowledge Bank save, which "
            "stays at Tier 1 until you decide."
        ),
    ]
    return "\n".join(lines)


# ── Persistence + proposal ──────────────────────────────────────────────────


def _upsert_entry(
    engine: Engine,
    *,
    user_id: str,
    period: str,
    start: datetime,
    end: datetime,
    content_md: str,
    sentiment: str,
    cited: dict[str, Any],
    now: datetime,
) -> uuid.UUID:
    from mike_common.db import Base

    table = Base.metadata.tables["journal_entry"]
    payload = {
        "period_end": end,
        "content_md": content_md,
        "sentiment": sentiment,
        "cited_metrics": json.dumps(cited, sort_keys=True),
        "updated_at": now,
    }
    with engine.begin() as conn:
        existing = conn.execute(
            select(table.c.id)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.period == period)
            .where(table.c.period_start == start)
        ).fetchone()
        if existing is not None:
            conn.execute(table.update().where(table.c.id == existing[0]).values(**payload))
            return uuid.UUID(str(existing[0]))
        entry_id = uuid.uuid4()
        conn.execute(
            table.insert().values(
                id=entry_id,
                user_id=uuid.UUID(user_id),
                period=period,
                period_start=start,
                created_at=now,
                **payload,
            )
        )
    return entry_id


def _propose_save(
    engine: Engine, *, user_id: str, entry_id: uuid.UUID, period: str,
    sentiment: str, now: datetime,
) -> uuid.UUID:
    from mike_common.approval.engine import ApprovalEngine
    from mike_common.db import Base

    tier_result = ApprovalEngine().evaluate(
        "journal_save",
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
                actor_service="analytics_service",
                action_type="journal_save",
                summary=f"Save reflection entry to the Knowledge Bank ({period})",
                diff=json.dumps(
                    {"entry_id": str(entry_id), "period": period, "sentiment": sentiment},
                    sort_keys=True,
                ),
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.1,
                scope_score=0.1,
                tier=int(tier_result.tier),
                tier_reasoning=f"{tier_result.reasoning}; reflection save proposal",
                context_profile=_PROFILE,
                expires_at=getattr(tier_result, "expires_at", None)
                or now + timedelta(days=7),
                status="pending",
            )
        )
        conn.execute(
            Base.metadata.tables["journal_entry"]
            .update()
            .where(Base.metadata.tables["journal_entry"].c.id == entry_id)
            .values(approval_id=approval_id)
        )
    return approval_id


def run_reflection(
    engine: Engine,
    *,
    user_id: str,
    period: str = DAY,
    now: datetime | None = None,
    propose_save: bool = True,
    llm_fn: Any = None,
) -> dict[str, Any]:
    """Compose (or refresh) the entry for ``period`` and optionally propose a save."""
    del llm_fn  # deterministic composition; an LLM seam would only rephrase
    reference = now or datetime.now(UTC)
    start, end = period_bounds(period, reference)
    metrics = aggregate(engine, user_id=user_id, start=start, end=end)
    sentiment = _sentiment(engine, user_id=user_id, start=start, end=end)
    if period == DAY:
        content = _compose_day(metrics, start=start, sentiment=sentiment)
    else:
        content = _compose_week(metrics, start=start, end=end, sentiment=sentiment)

    cited = {
        key: metrics[key]
        for key in (
            "tasks_completed",
            "tasks_in_progress",
            "meetings_held",
            "emails_sent",
            "kb_items_added",
            "conversations",
            "decisions_approved",
        )
    }
    entry_id = _upsert_entry(
        engine,
        user_id=user_id,
        period=period,
        start=start,
        end=end,
        content_md=content,
        sentiment=sentiment,
        cited=cited,
        now=reference,
    )
    approval_id = (
        _propose_save(
            engine,
            user_id=user_id,
            entry_id=entry_id,
            period=period,
            sentiment=sentiment,
            now=reference,
        )
        if propose_save
        else None
    )
    return {
        "entry_id": str(entry_id),
        "period": period,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "content_md": content,
        "sentiment": sentiment,
        "cited_metrics": cited,
        "approval_id": str(approval_id) if approval_id else None,
        "word_count": len(content.split()),
    }


__all__ = [
    "DAY",
    "PERIODS",
    "SENTIMENTS",
    "WEEK",
    "aggregate",
    "detect_reflection_trigger",
    "period_bounds",
    "run_reflection",
]
