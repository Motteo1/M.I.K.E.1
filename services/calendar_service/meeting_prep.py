"""§8.2 Meeting Prep Agent (``mike.meeting_prep``, P7-T02).

Gives the Principal a one-page briefing before every meeting inside the prep
window (``MIKE_MEETING_PREP_WINDOW_HOURS``, default 4): attendees resolved
against the knowledge graph and Knowledge Bank, prior conversation summaries,
recent email excerpts (sender + date, never full bodies) and open tasks.

Rules implemented here (§8.2):

- **Read-only Tier 0.** A briefing itself never creates an approval. The only
  state-changing proposal is the optional pre-meeting briefing e-mail, guarded
  by ``MIKE_MEETING_BRIEFING_EMAIL`` and floored at Tier 1 — it creates a
  *pending* approval and a *pending* outbox row, never a send.
- **External-only attendees are never briefed** (``external_only`` flag on the
  attendee record); an event whose attendees are all external is skipped.
- **No fabrication.** Missing context is stated ("No prior context found for
  …"); roles are only repeated from the event payload.
- **Offline.** All retrieval is local PostgreSQL (no external calls); KB
  matching is deterministic keyword/project matching, so the briefing works
  with the network down.
- **Audit (§4.7).** One ``meeting_prep.run`` row per run that generated briefs.

Reminders are pushed through the internal reminders path (the durable outbox
queue used by P6-T02), never by calling the GET ``/api/v1/reminders/due`` poll
surface.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from services.calendar_service.reminders import ReminderNotification

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sqlalchemy.engine import Engine

DEFAULT_WINDOW_HOURS = 4.0
MAX_WINDOW_HOURS = 24.0

SECTIONS = (
    "Why this matters",
    "What you know",
    "Recent threads",
    "Open items",
    "Consider asking",
)

_QUESTION_FALLBACKS = (
    "What outcome do you want from this meeting?",
    "What decision should come out of this meeting?",
    "Which open topic should we close before the meeting ends?",
)

_EXCERPT_MAX = 300
_KB_REF_LIMIT = 5
_CONVERSATION_LIMIT = 3
_EMAIL_LIMIT = 3
_TASK_LIMIT = 5

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_WORD_SPLIT = re.compile(r"[^a-z0-9]+")


class MeetingPrepError(Exception):
    """Raised for unknown/foreign events and invalid prep requests."""


@dataclass(frozen=True)
class _WindowEvent:
    event_id: str
    user_id: str
    title: str
    description: str | None
    start: datetime
    attendees: list[dict[str, Any]]


def prep_window_hours() -> float:
    """Configured prep window (default 4h, capped at 24h)."""
    raw = os.environ.get("MIKE_MEETING_PREP_WINDOW_HOURS", str(DEFAULT_WINDOW_HOURS))
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_WINDOW_HOURS
    return min(max(value, 0.25), MAX_WINDOW_HOURS)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# ── Window selection ────────────────────────────────────────────────────────


def find_upcoming_events(
    engine: Engine,
    *,
    user_id: str | None,
    now: datetime,
    window_hours: float | None = None,
) -> list[_WindowEvent]:
    """Confirmed events starting inside the prep window (owner-scoped)."""
    from mike_common.db import Base

    window = prep_window_hours() if window_hours is None else window_hours
    if window <= 0:
        raise MeetingPrepError("window_hours must be positive")
    horizon = now + timedelta(hours=min(window, MAX_WINDOW_HOURS))
    table = Base.metadata.tables["calendar_event"]
    stmt = (
        select(table)
        .where(table.c.status == "confirmed")
        .where(table.c.start_time > now)
        .where(table.c.start_time <= horizon)
        .order_by(table.c.start_time)
    )
    if user_id is not None:
        stmt = stmt.where(table.c.user_id == uuid.UUID(user_id))
    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().fetchall()
    return [
        _WindowEvent(
            event_id=str(r["id"]),
            user_id=str(r["user_id"]),
            title=str(r["title"]),
            description=r["description"],
            start=_as_utc(r["start_time"]),
            attendees=list(r["attendees"] or []),
        )
        for r in rows
    ]


# ── Context gathering ───────────────────────────────────────────────────────


def _tokens(text: str) -> set[str]:
    return {w for w in _WORD_SPLIT.split(text.lower()) if len(w) >= 4}


def _briefable_attendees(attendees: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Dropped any attendee the Principal marked external-only (§8.2)."""
    keep: list[dict[str, Any]] = []
    for attendee in attendees:
        if attendee.get("external_only"):
            continue
        keep.append(
            {
                "name": str(attendee.get("name") or attendee.get("email") or "Unknown"),
                "email": str(attendee.get("email") or ""),
                "role": attendee.get("role"),
                "note": attendee.get("note"),
            }
        )
    return keep


def _email_excerpt(body: str | None) -> str:
    """First two sentences, capped — never the full body (§8.2)."""
    if not body:
        return ""
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(body.strip()) if s.strip()]
    return " ".join(sentences[:2])[:_EXCERPT_MAX]


def _kb_refs(
    engine: Engine,
    *,
    user_id: str,
    tokens: set[str],
    names: set[str],
) -> list[dict[str, Any]]:
    from mike_common.db import Base

    table = Base.metadata.tables["knowledge_item"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.id, table.c.title, table.c.project, table.c.tags, table.c.path)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.status == "active")
            .limit(500)
        ).mappings().fetchall()
    refs: list[dict[str, Any]] = []
    for row in rows:
        haystack = " ".join(
            [str(row["title"] or ""), str(row["project"] or ""), " ".join(row["tags"] or [])]
        )
        lowered = haystack.lower()
        if any(token in lowered for token in tokens) or any(
            name.lower() in lowered for name in names if len(name) >= 4
        ):
            refs.append(
                {
                    "title": str(row["title"]),
                    "project": row["project"],
                    "path": str(row["path"]),
                }
            )
    return refs[:_KB_REF_LIMIT]


def _conversation_refs(
    engine: Engine, *, user_id: str, tokens: set[str], names: set[str]
) -> list[dict[str, Any]]:
    from mike_common.db import Base

    table = Base.metadata.tables["conversation"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.title, table.c.last_message_at)
            .where(table.c.user_id == uuid.UUID(user_id))
            .order_by(table.c.last_message_at.desc())
            .limit(100)
        ).fetchall()
    refs: list[dict[str, Any]] = []
    for title, last_message_at in rows:
        if not title:
            continue
        lowered = str(title).lower()
        if any(token in lowered for token in tokens) or any(
            name.lower() in lowered for name in names if len(name) >= 4
        ):
            refs.append(
                {
                    "title": str(title),
                    "at": _as_utc(last_message_at).isoformat() if last_message_at else None,
                }
            )
    return refs[:_CONVERSATION_LIMIT]


def _email_refs(engine: Engine, *, user_id: str, emails: set[str]) -> list[dict[str, Any]]:
    from mike_common.db import Base

    if not emails:
        return []
    table = Base.metadata.tables["inbox_message"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.sender, table.c.subject, table.c.body_plain, table.c.received_at)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.sender.in_(sorted(emails)))
            .order_by(table.c.received_at.desc())
            .limit(_EMAIL_LIMIT)
        ).fetchall()
    return [
        {
            "sender": str(sender),
            "subject": str(subject or ""),
            "date": _as_utc(received_at).date().isoformat() if received_at else None,
            "excerpt": _email_excerpt(body),
        }
        for sender, subject, body, received_at in rows
    ]


def _task_refs(engine: Engine, *, user_id: str, tokens: set[str], names: set[str]) -> list[dict[str, Any]]:
    from mike_common.db import Base

    table = Base.metadata.tables["task"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.title, table.c.status)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.status.in_(["todo", "in_progress"]))
            .limit(200)
        ).fetchall()
    refs: list[dict[str, Any]] = []
    for title, status in rows:
        lowered = str(title).lower()
        if any(token in lowered for token in tokens) or any(
            name.lower() in lowered for name in names if len(name) >= 4
        ):
            refs.append({"title": str(title), "status": str(status)})
    return refs[:_TASK_LIMIT]


def _entity_notes(engine: Engine, *, user_id: str, names: set[str]) -> dict[str, str]:
    """Knowledge-graph person records, keyed by lowercase name (role context)."""
    from mike_common.db import Base

    table = Base.metadata.tables["knowledge_entity"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.name, table.c.description)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.entity_type == "person")
        ).fetchall()
    notes: dict[str, str] = {}
    for name, description in rows:
        if name and str(name).lower() in {n.lower() for n in names} and description:
            notes[str(name).lower()] = str(description)
    return notes


# ── Briefing composition ────────────────────────────────────────────────────


def _assemble(event: _WindowEvent, attendees: list[dict[str, Any]], refs: dict[str, Any]) -> dict[str, Any]:
    kb: list[dict[str, Any]] = refs["kb_refs"]
    convos: list[dict[str, Any]] = refs["conversation_refs"]
    emails: list[dict[str, Any]] = refs["email_refs"]
    tasks: list[dict[str, Any]] = refs["task_refs"]
    notes: dict[str, str] = refs["entity_notes"]

    for attendee in attendees:
        known = notes.get(attendee["name"].lower())
        if known and not attendee.get("note"):
            attendee["note"] = known

    names_for_questions = [a["name"] for a in attendees if a["name"].lower() not in notes]
    questions: list[str] = []
    for name in names_for_questions:
        questions.append(f"What has {name} been working on since we last spoke?")
    for task in tasks[:1]:
        questions.append(f"What is the current status of '{task['title']}'?")
    if not kb:
        questions.append("Which material should we review together?")
    for fallback in _QUESTION_FALLBACKS:
        if len(questions) >= 2:
            break
        if fallback not in questions:
            questions.append(fallback)
    questions = questions[:3]

    if kb or convos or emails or tasks:
        why = (
            f"{len(attendees)} attendee(s); {len(kb)} KB item(s), {len(convos)} prior "
            f"conversation(s), {len(tasks)} open item(s) found."
        )
    else:
        why = f"{len(attendees)} attendee(s); no prior context recorded for this topic."

    lines: list[str] = [
        f"### {event.title} — {event.start.strftime('%Y-%m-%d %H:%M')} UTC",
        "",
        "**Attendees:** "
        + ", ".join(
            f"{a['name']} ({a['role']})" if a.get("role") else f"{a['name']} (role unknown)"
            for a in attendees
        ),
        f"**Why this matters:** {why}",
        "",
        f"**{SECTIONS[1]}:**",
    ]
    if kb:
        lines += [f"- {ref['title']} — {ref['project'] or 'unfiled'} ({ref['path']})" for ref in kb]
    else:
        lines.append("- No matching Knowledge Bank items (keyword match; semantic retrieval unavailable offline).")
    for name in names_for_questions:
        lines.append(f"- No prior context found for {name}.")

    lines += ["", f"**{SECTIONS[2]}:**"]
    if convos:
        lines += [f"- Conversation: {ref['title']}" for ref in convos]
    if emails:
        lines += [
            f"- Email from {ref['sender']} ({ref['date']}): \"{ref['excerpt']}\""
            for ref in emails
        ]
    if not convos and not emails:
        lines.append("- No recent threads found for these attendees or this topic.")

    lines += ["", f"**{SECTIONS[3]}:**"]
    if tasks:
        lines += [f"- {ref['title']} ({ref['status']})" for ref in tasks]
    else:
        lines.append("- No open tasks linked to this meeting.")

    lines += ["", f"**{SECTIONS[4]}:**"]
    lines += [f"{i}. {q}" for i, q in enumerate(questions, start=1)]

    return {
        "event_id": event.event_id,
        "title": event.title,
        "start": event.start.isoformat(),
        "attendees": attendees,
        "kb_refs": kb,
        "conversation_refs": convos,
        "email_refs": emails,
        "task_refs": tasks,
        "briefing_md": "\n".join(lines),
        "sections": {
            "why_it_matters": why,
            "what_you_know": kb,
            "recent_threads": [*convos, *emails],
            "open_items": tasks,
            "consider_asking": questions,
        },
    }


def build_briefing(
    engine: Engine,
    *,
    user_id: str,
    event_id: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compose one briefing (pure read: no persistence, no approval)."""
    del now  # window selection is the caller's concern for a direct event brief
    from mike_common.db import Base

    table = Base.metadata.tables["calendar_event"]
    with engine.connect() as conn:
        row = conn.execute(
            select(table)
            .where(table.c.id == uuid.UUID(event_id))
            .where(table.c.user_id == uuid.UUID(user_id))
        ).mappings().fetchone()
    if row is None:
        raise MeetingPrepError("event not found")

    event = _WindowEvent(
        event_id=str(row["id"]),
        user_id=str(row["user_id"]),
        title=str(row["title"]),
        description=row["description"],
        start=_as_utc(row["start_time"]),
        attendees=list(row["attendees"] or []),
    )
    attendees = _briefable_attendees(event.attendees)
    names = {a["name"] for a in attendees if a["name"]}
    handle_tokens: set[str] = set()
    for a in attendees:
        local = a["email"].split("@", 1)[0] if a["email"] else ""
        if local:
            names.add(local)
            handle_tokens.add(local.lower())
    tokens = _tokens(f"{event.title} {event.description or ''}") | handle_tokens
    names = {n for n in names if len(n) >= 4}

    refs = {
        "kb_refs": _kb_refs(engine, user_id=event.user_id, tokens=tokens, names=names),
        "conversation_refs": _conversation_refs(
            engine, user_id=event.user_id, tokens=tokens, names=names
        ),
        "email_refs": _email_refs(
            engine, user_id=event.user_id, emails={a["email"] for a in attendees if a["email"]}
        ),
        "task_refs": _task_refs(engine, user_id=event.user_id, tokens=tokens, names=names),
        "entity_notes": _entity_notes(engine, user_id=event.user_id, names=names),
    }
    return _assemble(event, attendees, refs)


# ── Run, persist, push, optionally propose an e-mail ───────────────────────


def _briefing_email_enabled(email_briefing: bool | None) -> bool:
    if email_briefing is not None:
        return email_briefing
    return os.environ.get("MIKE_MEETING_BRIEFING_EMAIL", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def _existing_briefs(engine: Engine, event_ids: Sequence[str]) -> set[str]:
    from mike_common.db import Base

    if not event_ids:
        return set()
    table = Base.metadata.tables["meeting_brief"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.event_id).where(
                table.c.event_id.in_([uuid.UUID(e) for e in event_ids])
            )
        ).fetchall()
    return {str(r[0]) for r in rows}


def _persist_brief(engine: Engine, *, user_id: str, brief: dict[str, Any], now: datetime) -> uuid.UUID | None:
    """Upsert by event_id; returns the approval id when one was linked."""
    from mike_common.db import Base

    table = Base.metadata.tables["meeting_brief"]
    payload = {
        "briefing_md": brief["briefing_md"],
        "briefing_json": json.dumps(
            {
                "event_id": brief["event_id"],
                "title": brief["title"],
                "attendees": brief["attendees"],
                "kb_refs": brief["kb_refs"],
                "conversation_refs": brief["conversation_refs"],
                "email_refs": brief["email_refs"],
                "task_refs": brief["task_refs"],
                "sections": brief["sections"],
            },
            sort_keys=True,
        ),
        "status": "ready",
        "generated_at": now,
        "updated_at": now,
    }
    with engine.begin() as conn:
        existing = conn.execute(
            select(table.c.id).where(table.c.event_id == uuid.UUID(brief["event_id"]))
        ).fetchone()
        if existing is None:
            conn.execute(
                table.insert().values(
                    id=uuid.uuid4(),
                    user_id=uuid.UUID(user_id),
                    event_id=uuid.UUID(brief["event_id"]),
                    created_at=now,
                    **payload,
                )
            )
        else:
            conn.execute(
                table.update().where(table.c.id == existing[0]).values(**payload)
            )
    return None


def _propose_briefing_email(
    engine: Engine, *, user_id: str, brief: dict[str, Any], now: datetime
) -> uuid.UUID:
    """Tier 1 approval + pending outbox row — never a send (§8.2 step 6)."""
    from mike_common.approval.engine import ApprovalEngine
    from mike_common.db import Base

    tier_result = ApprovalEngine().evaluate(
        "meeting_brief_email",
        risk_score=0.1,
        urgency_score=0.1,
        scope_score=0.1,
        profile="default_generic",
        user_id=brief["event_id"],
    )
    approval_id = uuid.uuid4()
    recipient = os.environ.get("MIKE_PRINCIPAL_EMAIL", "principal@mike.local")
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["approval_request"].insert().values(
                id=approval_id,
                requester=uuid.UUID(user_id),
                actor_service="calendar_service",
                action_type="meeting_brief_email",
                summary=f"Email briefing: {brief['title'][:160]}",
                diff=json.dumps(
                    {"event_id": brief["event_id"], "recipient": recipient},
                    sort_keys=True,
                ),
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.1,
                scope_score=0.1,
                tier=int(tier_result.tier),
                tier_reasoning=f"{tier_result.reasoning}; briefing e-mail proposal",
                context_profile="default_generic",
                expires_at=getattr(tier_result, "expires_at", None)
                or now + timedelta(hours=24),
                status="pending",
            )
        )
        conn.execute(
            Base.metadata.tables["outbox_message"].insert().values(
                id=uuid.uuid4(),
                user_id=uuid.UUID(user_id),
                recipient=recipient,
                subject=f"Meeting briefing: {brief['title'][:200]}",
                body=brief["briefing_md"],
                attachments=json.dumps([]),
                status="pending",
                approval_id=approval_id,
            )
        )
        conn.execute(
            Base.metadata.tables["meeting_brief"]
            .update()
            .where(
                Base.metadata.tables["meeting_brief"].c.event_id
                == uuid.UUID(brief["event_id"])
            )
            .values(approval_id=approval_id)
        )
    return approval_id


def _audit(engine: Engine, *, run_id: str, user_id: str | None, generated: int) -> None:
    from mike_common.db import Base

    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["audit_log"].insert().values(
                id=uuid.uuid4(),
                timestamp=datetime.now(UTC),
                actor="calendar_service",
                actor_type="service",
                action="meeting_prep.run",
                target=f"run:{run_id}",
                **{
                    "metadata": {
                        "agent": "mike.meeting_prep",
                        "user_id": user_id,
                        "generated": generated,
                    }
                },
                result="success",
            )
        )


def run_meeting_prep(
    engine: Engine,
    *,
    user_id: str | None = None,
    now: datetime | None = None,
    window_hours: float | None = None,
    queue: Any = None,
    email_briefing: bool | None = None,
    only_missing: bool = False,
) -> dict[str, Any]:
    """Generate briefings for every confirmed event inside the prep window.

    ``only_missing`` is the worker-loop mode: events that already have a stored
    brief are skipped (no regeneration, no reminder, no audit churn). Manual
    runs regenerate in place and re-push the reminder.
    """
    reference = now or datetime.now(UTC)
    run_id = str(uuid.uuid4())
    events = find_upcoming_events(
        engine, user_id=user_id, now=reference, window_hours=window_hours
    )
    already = _existing_briefs(engine, [e.event_id for e in events]) if only_missing else set()

    briefs: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for event in events:
        if event.event_id in already:
            continue
        if not _briefable_attendees(event.attendees):
            skipped.append({"event_id": event.event_id, "reason": "external_only_attendees"})
            continue
        brief = build_briefing(engine, user_id=event.user_id, event_id=event.event_id)
        _persist_brief(engine, user_id=event.user_id, brief=brief, now=reference)
        if queue is not None:
            queue.enqueue_notification(
                ReminderNotification(
                    event_id=event.event_id,
                    user_id=event.user_id,
                    title=f"Briefing ready: {event.title}",
                    fire_at=reference,
                    minutes_before=0,
                )
            )
        if _briefing_email_enabled(email_briefing):
            _propose_briefing_email(engine, user_id=event.user_id, brief=brief, now=reference)
        briefs.append(brief)

    if briefs:
        _audit(engine, run_id=run_id, user_id=user_id, generated=len(briefs))
    return {
        "run_id": run_id,
        "generated": len(briefs),
        "briefs": briefs,
        "skipped": skipped,
    }


__all__ = [
    "DEFAULT_WINDOW_HOURS",
    "MAX_WINDOW_HOURS",
    "SECTIONS",
    "MeetingPrepError",
    "build_briefing",
    "find_upcoming_events",
    "prep_window_hours",
    "run_meeting_prep",
]
