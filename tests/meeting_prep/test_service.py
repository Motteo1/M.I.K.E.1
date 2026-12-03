"""P7-T02: Meeting Prep Agent service contracts (tests-first, ARCHITECTURE §8.2).

Covers the deterministic core of `mike.meeting_prep`:
- 4-hour prep window selection over confirmed calendar events,
- attendee resolution against knowledge_entity + KB items, conversations,
  recent email excerpts and open tasks,
- "external only" attendees are never briefed,
- no fabrication: missing context is stated, never invented,
- briefing markdown structure + structured JSON refs,
- one durable reminder push per brief (internal reminders path),
- optional Tier 1 briefing-email proposal behind
  `MIKE_MEETING_BRIEFING_EMAIL`, and §4.7 audit rows.
"""

from __future__ import annotations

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


def _seed_event(
    engine: Engine,
    user_id: str,
    *,
    title: str,
    starts_in_hours: float = 2.0,
    attendees: list[dict[str, Any]] | None = None,
    status: str = "confirmed",
    description: str | None = None,
) -> str:
    _seed_user(engine, user_id)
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
    start = datetime.now(UTC) + timedelta(hours=starts_in_hours)
    event_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["calendar_event"].insert().values(
                id=event_id,
                user_id=uuid.UUID(user_id),
                account_id=account_id,
                title=title,
                description=description,
                start_time=start,
                end_time=start + timedelta(hours=1),
                attendees=attendees
                if attendees is not None
                else [{"name": "Alice Chen", "email": "alice@example.com"}],
                status=status,
                source="local",
            )
        )
    return str(event_id)


def _seed_kb_item(
    engine: Engine, user_id: str, *, title: str, project: str | None, path: str
) -> str:
    _seed_user(engine, user_id)
    domain_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["knowledge_domain"].insert().values(
                id=domain_id, user_id=uuid.UUID(user_id), path=f"/kb/{user_id[:6]}", name="kb"
            )
        )
    item_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["knowledge_item"].insert().values(
                id=item_id,
                user_id=uuid.UUID(user_id),
                domain_id=domain_id,
                path=path,
                file_hash="0" * 64,
                title=title,
                project=project,
                type="reference",
                format="md",
                source="upload",
                status="active",
            )
        )
    return str(item_id)


def _seed_conversation(engine: Engine, user_id: str, *, title: str) -> str:
    _seed_user(engine, user_id)
    convo_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["conversation"].insert().values(
                id=convo_id,
                user_id=uuid.UUID(user_id),
                title=title,
                summary_status="summarized",
            )
        )
    return str(convo_id)


def _seed_task(engine: Engine, user_id: str, *, title: str, status: str = "todo") -> str:
    _seed_user(engine, user_id)
    task_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["task"].insert().values(
                id=task_id,
                user_id=uuid.UUID(user_id),
                title=title,
                status=status,
                priority=2,
                source="manual",
            )
        )
    return str(task_id)


def _seed_email(
    engine: Engine, user_id: str, *, sender: str, subject: str, body_plain: str
) -> None:
    _seed_user(engine, user_id)
    email_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["inbox_message"].insert().values(
                id=email_id,
                user_id=uuid.UUID(user_id),
                message_uid=f"uid-{email_id}",
                sender=sender,
                recipients=["principal@mike.local"],
                subject=subject,
                body_plain=body_plain,
                received_at=datetime.now(UTC),
                processed=True,
            )
        )


class _FakeQueue:
    def __init__(self) -> None:
        self.notifications: list[Any] = []

    def enqueue_notification(self, notification: Any) -> None:
        self.notifications.append(notification)


# ── Window selection ────────────────────────────────────────────────────────


def test_only_confirmed_events_inside_the_prep_window_are_selected(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    soon = _seed_event(engine, user, title="Design review", starts_in_hours=1.0)
    _seed_event(engine, user, title="Far away", starts_in_hours=10.0)
    _seed_event(engine, user, title="Already started", starts_in_hours=-0.5)
    _seed_event(engine, user, title="Cancelled", starts_in_hours=1.0, status="cancelled")

    result = run_meeting_prep(engine, user_id=user, queue=_FakeQueue())
    assert result["generated"] == 1
    assert [b["event_id"] for b in result["briefs"]] == [soon]


def test_prep_window_is_configurable(engine: Engine, monkeypatch: Any) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    monkeypatch.setenv("MIKE_MEETING_PREP_WINDOW_HOURS", "8")
    user = str(uuid.uuid4())
    _seed_event(engine, user, title="Late sync", starts_in_hours=6.0)
    result = run_meeting_prep(engine, user_id=user, queue=_FakeQueue())
    assert result["generated"] == 1


# ── Attendee rules ──────────────────────────────────────────────────────────


def test_external_only_attendee_is_never_briefed(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import build_briefing

    user = str(uuid.uuid4())
    event_id = _seed_event(
        engine,
        user,
        title="Partner catch-up",
        attendees=[
            {"name": "Alice Chen", "email": "alice@example.com"},
            {"name": "Hidden Vendor", "email": "vendor@example.org", "external_only": True},
        ],
    )
    brief = build_briefing(engine, user_id=user, event_id=event_id)
    emails = [a["email"] for a in brief["attendees"]]
    assert "alice@example.com" in emails
    assert "vendor@example.org" not in emails
    assert "Hidden Vendor" not in brief["briefing_md"]


def test_event_with_only_external_attendees_is_skipped(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    _seed_event(
        engine,
        user,
        title="Vendor only",
        attendees=[{"name": "V", "email": "v@external.example", "external_only": True}],
    )
    result = run_meeting_prep(engine, user_id=user, queue=_FakeQueue())
    assert result["generated"] == 0
    assert result["skipped"] and result["skipped"][0]["reason"] == "external_only_attendees"


# ── Context gathering / no fabrication ──────────────────────────────────────


def test_unknown_attendee_is_reported_not_invented(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import build_briefing

    user = str(uuid.uuid4())
    event_id = _seed_event(engine, user, title="Intro call")
    brief = build_briefing(engine, user_id=user, event_id=event_id)
    assert "No prior context found for Alice Chen" in brief["briefing_md"]
    assert all(a["role"] is None for a in brief["attendees"])


def test_kb_items_and_conversations_and_tasks_are_collected(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import build_briefing

    user = str(uuid.uuid4())
    _seed_kb_item(engine, user, title="Q4 roadmap", project="roadmap", path="/kb/q4.md")
    _seed_conversation(engine, user, title="Roadmap review with Alice")
    _seed_task(engine, user, title="Prepare roadmap slides")
    _seed_task(engine, user, title="Send invoice", status="done")
    event_id = _seed_event(engine, user, title="Roadmap planning")

    brief = build_briefing(engine, user_id=user, event_id=event_id)
    assert any(ref["path"] == "/kb/q4.md" for ref in brief["kb_refs"])
    assert any("Roadmap" in ref["title"] for ref in brief["conversation_refs"])
    assert [ref["title"] for ref in brief["task_refs"]] == ["Prepare roadmap slides"]


def test_email_refs_are_short_excerpts_with_sender(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import build_briefing

    user = str(uuid.uuid4())
    long_body = "Alice here about the roadmap. Second sentence kept. " + "FILLER " * 200
    _seed_email(
        engine, user, sender="alice@example.com", subject="Roadmap thoughts", body_plain=long_body
    )
    event_id = _seed_event(engine, user, title="Roadmap review")
    brief = build_briefing(engine, user_id=user, event_id=event_id)
    assert brief["email_refs"], brief["briefing_md"]
    ref = brief["email_refs"][0]
    assert ref["sender"] == "alice@example.com"
    assert ref["excerpt"].startswith("Alice here about the roadmap")
    assert "FILLER FILLER" not in ref["excerpt"]
    assert len(ref["excerpt"]) <= 300


def test_briefing_markdown_has_required_sections(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import SECTIONS, build_briefing

    user = str(uuid.uuid4())
    event_id = _seed_event(engine, user, title="Weekly sync")
    brief = build_briefing(engine, user_id=user, event_id=event_id)
    md = brief["briefing_md"]
    for section in SECTIONS:
        assert section in md, f"missing section {section!r}"


def test_consider_asking_has_two_or_three_questions(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import build_briefing

    user = str(uuid.uuid4())
    event_id = _seed_event(engine, user, title="Budget review")
    brief = build_briefing(engine, user_id=user, event_id=event_id)
    questions = brief["sections"]["consider_asking"]
    assert 2 <= len(questions) <= 3


# ── Persistence, idempotency, reminders, audit ─────────────────────────────


def test_run_persists_one_brief_row_and_is_idempotent(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    event_id = _seed_event(engine, user, title="Weekly sync")
    first = run_meeting_prep(engine, user_id=user, queue=_FakeQueue())
    second = run_meeting_prep(engine, user_id=user, queue=_FakeQueue())
    assert first["generated"] == 1
    assert second["generated"] == 1  # regenerated, not duplicated

    with engine.connect() as conn:
        rows = conn.execute(
            select(Base.metadata.tables["meeting_brief"].c.event_id)
            .where(Base.metadata.tables["meeting_brief"].c.event_id == uuid.UUID(event_id))
        ).fetchall()
    assert len(rows) == 1


def test_reminder_is_pushed_once_per_event(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    _seed_event(engine, user, title="Weekly sync")
    queue = _FakeQueue()
    run_meeting_prep(engine, user_id=user, queue=queue)
    assert len(queue.notifications) == 1
    assert "Weekly sync" in queue.notifications[0].title


def test_run_is_audited(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    _seed_event(engine, user, title="Weekly sync")
    run_meeting_prep(engine, user_id=user, queue=_FakeQueue())
    with engine.connect() as conn:
        rows = conn.execute(
            select(Base.metadata.tables["audit_log"].c.action).where(
                Base.metadata.tables["audit_log"].c.action == "meeting_prep.run"
            )
        ).fetchall()
    assert rows


def test_user_scoping(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    me = str(uuid.uuid4())
    other = str(uuid.uuid4())
    _seed_event(engine, other, title="Someone else")
    assert run_meeting_prep(engine, user_id=me, queue=_FakeQueue())["generated"] == 0


# ── Optional briefing email (Tier 1 proposal, never a send) ─────────────────


def test_no_email_proposal_without_the_flag(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    _seed_event(engine, user, title="Weekly sync")
    run_meeting_prep(engine, user_id=user, queue=_FakeQueue(), email_briefing=False)
    with engine.connect() as conn:
        rows = conn.execute(
            select(Base.metadata.tables["approval_request"].c.id).where(
                Base.metadata.tables["approval_request"].c.action_type == "meeting_brief_email"
            )
        ).fetchall()
    assert not rows


def test_email_proposal_is_tier1_and_never_sent(engine: Engine) -> None:
    from services.calendar_service.meeting_prep import run_meeting_prep

    user = str(uuid.uuid4())
    _seed_event(engine, user, title="Weekly sync")
    run_meeting_prep(engine, user_id=user, queue=_FakeQueue(), email_briefing=True)

    approvals = Base.metadata.tables["approval_request"]
    outbox = Base.metadata.tables["outbox_message"]
    with engine.connect() as conn:
        approval = conn.execute(
            select(approvals.c.id, approvals.c.tier, approvals.c.status).where(
                approvals.c.action_type == "meeting_brief_email"
            )
        ).fetchone()
        outbox_rows = conn.execute(select(outbox.c.status, outbox.c.approval_id)).fetchall()
    assert approval is not None
    assert approval.tier == 1
    assert approval.status == "pending"
    assert outbox_rows and all(r.status == "pending" for r in outbox_rows)


def test_unknown_event_raises(engine: Engine) -> None:
    import pytest

    from services.calendar_service.meeting_prep import MeetingPrepError, build_briefing

    with pytest.raises(MeetingPrepError):
        build_briefing(engine, user_id=str(uuid.uuid4()), event_id=str(uuid.uuid4()))


def test_foreign_event_raises(engine: Engine) -> None:
    import pytest

    from services.calendar_service.meeting_prep import MeetingPrepError, build_briefing

    owner = str(uuid.uuid4())
    event_id = _seed_event(engine, owner, title="Private")
    with pytest.raises(MeetingPrepError):
        build_briefing(engine, user_id=str(uuid.uuid4()), event_id=event_id)
