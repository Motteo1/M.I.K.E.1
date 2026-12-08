"""P7-T01: Inbox Triage Agent service contracts (tests-first, ARCHITECTURE §8.1).

Covers the deterministic core of `mike.inbox_triage`:
- classification fallback (urgent / needs_reply / fyi / spam / delegation),
- §4.3 tier routing (Tier 1 proposals, Tier 2 destructive + PII gate),
- reply drafting via the injected LLM seam with thread-history handling,
- one approval_batch per run + audited §4.7 rows,
- offline behavior and user scoping.
All email content is untrusted data (§4.4 L1 CDATA) — assertions pin that.
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select

from mike_common.db import Base
from services.outbox_inbox.triage import (
    CLASSIFICATIONS,
    MAX_BATCH,
    TriageError,
    classify_email,
    draft_replies_batch,
    run_triage,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine


# ── Helpers ──────────────────────────────────────────────────────────────────


def _seed_user(engine: Engine, user_id: str) -> None:
    """Insert the owning user row (approval_batch.user_id has a real FK)."""
    from contextlib import suppress

    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, suppress(IntegrityError):
        # Multi-email tests seed the same user twice; the first row wins.
        conn.execute(
            Base.metadata.tables["user"].insert().values(
                id=uuid.UUID(user_id),
                username=f"u{user_id[:8]}",
                password_hash="h",
                role="user",
            )
        )


def _seed_inbox(
    engine: Engine,
    user_id: str,
    *,
    subject: str,
    body_plain: str,
    sender: str = "alice@example.com",
    thread_id: str | None = None,
    received_offset_minutes: int = 0,
) -> str:
    from datetime import UTC, datetime, timedelta

    _seed_user(engine, user_id)

    email_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["inbox_message"].insert().values(
                id=email_id,
                user_id=uuid.UUID(user_id),
                message_uid=f"uid-{email_id}",
                sender=sender,
                recipients=[f"{user_id}@mike.local"],
                subject=subject,
                body_plain=body_plain,
                thread_id=thread_id,
                received_at=datetime.now(UTC) + timedelta(minutes=received_offset_minutes),
                processed=False,
            )
        )
    return str(email_id)


def _inbox_row(engine: Engine, email_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            select(Base.metadata.tables["inbox_message"].c.triage_label,
                   Base.metadata.tables["inbox_message"].c.triaged_at,
                   Base.metadata.tables["inbox_message"].c.processed)
            .where(Base.metadata.tables["inbox_message"].c.id == uuid.UUID(email_id))
        ).fetchone()


# ── Classification fallback (deterministic, offline) ────────────────────────


def test_classification_taxonomy_is_exactly_spec() -> None:
    assert set(CLASSIFICATIONS) == {"urgent", "needs_reply", "fyi", "spam", "delegation"}


def test_fallback_classifies_urgent() -> None:
    result = classify_email(
        {"subject": "Action required today", "body_plain": "Deadline today end of day."}
    )
    assert result["classification"] == "urgent"


def test_fallback_classifies_question_as_needs_reply() -> None:
    result = classify_email(
        {"subject": "Quick question", "body_plain": "Can we move the demo to Tuesday?"}
    )
    assert result["classification"] == "needs_reply"


def test_fallback_defaults_to_fyi() -> None:
    result = classify_email(
        {"subject": "FYI", "body_plain": "Notes from the vendor call yesterday."}
    )
    assert result["classification"] == "fyi"


def test_fallback_classifies_delegation() -> None:
    result = classify_email(
        {
            "subject": "Handling this",
            "body_plain": "I will process the vendor contract on your behalf.",
        }
    )
    assert result["classification"] == "delegation"


def test_fallback_labels_max_three() -> None:
    result = classify_email(
        {
            "subject": "Finance deadline action required",
            "body_plain": "urgent asap deadline invoice wire-transfer no-reply",
        }
    )
    assert len(result["labels"]) <= 3


# ── Tier routing (§8.1 tier map) ────────────────────────────────────────────


def test_run_batches_tier1_proposals_under_one_batch(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_inbox(engine, user, subject="Budget notes", body_plain="FYI monthly spend recap.")
    result = run_triage(engine, user_id=user)
    assert result["processed"] == 1
    assert result["batch_id"] is not None
    assert isinstance(result["batch_summary"], str) and result["batch_summary"]
    item = result["items"][0]
    assert item["tier"] == 1
    assert item["action_type"] == "inbox_triage"

    with engine.connect() as conn:
        batch = conn.execute(
            select(Base.metadata.tables["approval_batch"].c.max_tier,
                   Base.metadata.tables["approval_batch"].c.size)
            .where(Base.metadata.tables["approval_batch"].c.id == uuid.UUID(result["batch_id"]))
        ).fetchone()
        reqs = conn.execute(
            select(Base.metadata.tables["approval_request"].c.tier,
                   Base.metadata.tables["approval_request"].c.action_type,
                   Base.metadata.tables["approval_request"].c.status)
            .where(Base.metadata.tables["approval_request"].c.batch_id == uuid.UUID(result["batch_id"]))
        ).fetchall()
    assert batch is not None
    assert batch.max_tier == 1 and batch.size == 1
    assert len(reqs) == 1
    assert reqs[0].tier == 1
    assert reqs[0].action_type == "inbox_triage"
    assert reqs[0].status == "pending"


def test_run_mixed_tiers_share_the_batch_with_max_tier(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_inbox(engine, user, subject="Budget notes", body_plain="FYI monthly spend recap.")
    _seed_inbox(
        engine,
        user,
        subject="Invoice",
        body_plain="Please pay the wire transfer to our bank account today.",
    )
    result = run_triage(engine, user_id=user)
    tiers = {item["tier"] for item in result["items"]}
    assert 2 in tiers
    assert len(result["items"]) == 2
    with engine.connect() as conn:
        batch = conn.execute(
            select(Base.metadata.tables["approval_batch"].c.max_tier)
            .where(Base.metadata.tables["approval_batch"].c.id == uuid.UUID(result["batch_id"]))
        ).fetchone()
    assert batch is not None
    assert batch.max_tier == 2


def test_destructive_label_escalates_to_destructive_action_type(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(
        engine, user, sender="no-reply@promo.example.com",
        subject="You won", body_plain="Claim your prize now, this is not spam.",
    )
    result = run_triage(engine, user_id=user)
    item = next(i for i in result["items"] if i["email_id"] == email_id)
    assert item["tier"] == 2
    assert item["action_type"] == "inbox_triage_destructive"
    assert "delete" in item["reasoning"].lower() or "spam" in item["reasoning"].lower()


def test_pii_email_is_never_tier1(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(
        engine, user,
        subject="Checkout",
        body_plain="Card used: 4111 1111 1111 1111 — keep the login credentials safe.",
    )
    result = run_triage(engine, user_id=user)
    item = next(i for i in result["items"] if i["email_id"] == email_id)
    assert item["tier"] >= 2, "§8.1: PII/credential content must route Tier 2"


def test_run_audit_logs_the_batch(engine: Engine) -> None:
    user = str(uuid.uuid4())
    _seed_inbox(engine, user, subject="Hello", body_plain="FYI.")
    run_triage(engine, user_id=user)
    with engine.connect() as conn:
        rows = conn.execute(
            select(Base.metadata.tables["audit_log"].c.action,
                   Base.metadata.tables["audit_log"].c.result)
            .where(Base.metadata.tables["audit_log"].c.action == "inbox_triage.run")
        ).fetchall()
    assert rows, "§4.7: a triage run must land an audit row"
    assert rows[-1].result == "success"


def test_empty_inbox_is_a_clean_no_batch_run(engine: Engine) -> None:
    user = str(uuid.uuid4())
    result = run_triage(engine, user_id=user)
    assert result["processed"] == 0
    assert result["items"] == []
    assert result["batch_id"] is None
    assert result["batch_summary"] is None


# ── Reply drafting (LLM seam + thread handling) ─────────────────────────────


def test_reply_draft_uses_llm_seam_and_thread_history(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(
        engine, user,
        thread_id="thread-1",
        subject="Can we shift the demo to Tuesday?",
        body_plain="Can we shift the product demo to Tuesday afternoon?",
    )

    captured: dict[str, str] = {}

    def draft_fn(email: Any, context: str) -> str:
        captured["body"] = email["body_plain"] or ""
        captured["context"] = context
        return "Sure — Tuesday 14:00 works. I'll send the agenda beforehand."

    result = run_triage(engine, user_id=user, draft_fn=draft_fn)
    item = next(i for i in result["items"] if i["email_id"] == email_id)
    assert item["classification"] == "needs_reply"
    assert item["reply_draft"] == "Sure — Tuesday 14:00 works. I'll send the agenda beforehand."
    # §4.4 L1: the untrusted body reached the drafting seam behind the real
    # escape_external_content envelope (external-content tag + CDATA inside).
    assert captured["body"].startswith('<external-content source="email"')
    assert "<![CDATA[" in captured["body"]
    assert "thread" in captured["context"].lower() or captured["context"] != ""


def test_reply_draft_without_thread_history_is_refused_with_note(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(
        engine, user,
        thread_id=None,
        subject="Can you send the invoice?",
        body_plain="Could you send over the overdue invoice?",
    )
    result = run_triage(
        engine, user_id=user, draft_fn=lambda _e, _c: "Should not be used."
    )
    item = next(i for i in result["items"] if i["email_id"] == email_id)
    assert item["classification"] == "needs_reply"
    assert item["reply_draft"] is None
    assert "insufficient context" in item["reasoning"].lower()


def test_llm_draft_seam_is_called_once_for_a_batch(engine: Engine) -> None:
    """T10: one seam call per ≤10 needs_reply emails, not one per email."""
    user = str(uuid.uuid4())
    ids = [
        _seed_inbox(
            engine, user,
            thread_id=f"thread-{n}",
            subject="Can we meet?",
            body_plain="Can we meet this week?",
        )
        for n in range(3)
    ]
    calls: list[str] = []

    def seam(payload: str) -> str:
        calls.append(payload)
        request = json.loads(payload)
        return json.dumps(
            {entry["email_id"]: f"Draft for {entry['email_id'][:8]}" for entry in request["emails"]}
        )

    result = run_triage(engine, user_id=user, llm_draft_seam=seam)
    assert len(calls) == 1, "three drafts must share one batched seam call"
    assert "<![CDATA[" in calls[0]
    items = {item["email_id"]: item for item in result["items"]}
    for email_id in ids:
        assert items[email_id]["reply_draft"] == f"Draft for {email_id[:8]}"


def test_malformed_batch_draft_is_refused_with_note(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(
        engine, user, thread_id="t", subject="Question", body_plain="Question for you?"
    )
    result = run_triage(engine, user_id=user, llm_draft_seam=lambda _payload: "not json")
    item = next(i for i in result["items"] if i["email_id"] == email_id)
    assert item["reply_draft"] is None
    assert "insufficient context" in item["reasoning"].lower()


def test_batch_draft_caps_each_reply_at_150_words() -> None:
    long_draft = " ".join(f"word{n}" for n in range(400))
    drafts = draft_replies_batch(
        [
            (
                {"email_id": "e1", "body_plain": "hi", "subject": "s", "sender": "a@b.c"},
                "context",
            )
        ],
        lambda _payload: json.dumps({"e1": long_draft}),
    )
    assert len(drafts["e1"].split()) == 150


def test_draft_is_capped_at_150_words(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(
        engine, user, thread_id="t", subject="Question", body_plain="Question for you?"
    )
    result = run_triage(
        engine,
        user_id=user,
        draft_fn=lambda e, c: " ".join(f"word{i}" for i in range(400)),
    )
    item = next(i for i in result["items"] if i["email_id"] == email_id)
    assert len((item["reply_draft"] or "").split()) <= 150


# ── Persisted state, scoping, limits ───────────────────────────────────────


def test_run_marks_emails_processed_and_labels_persist(engine: Engine) -> None:
    user = str(uuid.uuid4())
    email_id = _seed_inbox(engine, user, subject="Notes", body_plain="FYI.")
    run_triage(engine, user_id=user)
    row = _inbox_row(engine, email_id)
    assert row is not None
    assert row.triage_label == "fyi"
    assert row.triaged_at is not None
    assert row.processed is True
    # Second run finds nothing unprocessed.
    second = run_triage(engine, user_id=user)
    assert second["processed"] == 0 and second["batch_id"] is None


def test_run_is_scoped_to_the_other_user(engine: Engine) -> None:
    owner = str(uuid.uuid4())
    stranger = str(uuid.uuid4())
    mine = _seed_inbox(engine, owner, subject="Mine", body_plain="FYI.")
    _seed_inbox(engine, stranger, subject="Theirs", body_plain="FYI.")
    result = run_triage(engine, user_id=owner)
    ids = {i["email_id"] for i in result["items"]}
    assert ids == {mine}


def test_limit_is_clamped_to_engine_batch_cap(engine: Engine) -> None:
    user = str(uuid.uuid4())
    for n in range(4):
        _seed_inbox(engine, user, subject=f"e{n}", body_plain="FYI.")
    result = run_triage(engine, user_id=user, limit=2)
    assert result["processed"] == 2


def test_limit_zero_raises(engine: Engine) -> None:
    with pytest.raises(TriageError):
        run_triage(engine, user_id=str(uuid.uuid4()), limit=0)


def test_batch_cap_constant_matches_engine() -> None:
    from mike_common.approval.engine import ApprovalEngine

    assert ApprovalEngine.max_batch_size == MAX_BATCH
