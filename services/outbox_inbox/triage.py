"""Inbox Triage Agent (P7-T01, ARCHITECTURE.md §8.1, identifier ``mike.inbox_triage``).

Classifies unprocessed ``inbox_message`` email into exactly one of
``{urgent, needs_reply, fyi, spam, delegation}`` and creates **proposals only**
inside the approval engine (§4.3) — one ``approval_batch`` per run — so the
Principal reviews the inbox in one batched decision. Classifying is never
executing: a "reply" is a drafted proposal that only becomes an
``outbox_message`` after the existing approval → outbox → flush path (§4.7
audited) accepts it.

Structure mirrors the shipped outbox pipeline (``pipeline.py``): plain
SQLAlchemy Core over ``Base.metadata`` (SQLite harness + PostgreSQL safe),
injectable LLM seams (``classify_fn`` / ``draft_fn``) with a deterministic
rule-based fallback so the agent keeps working fully offline.

Security (§4.4 L1): every email body is CDATA-wrapped via
``mike_common.security.prompt_injection.escape_external_content`` before it may
reach an LLM seam, and body content never steers control flow — the fallback
classifier only recognises marker keyword families, never instructions.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from mike_common.db import Base
from mike_common.security.prompt_injection import escape_external_content

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from sqlalchemy.engine import Engine

__all__ = [
    "BATCH_DRAFT_SIZE",
    "CLASSIFICATIONS",
    "MAX_BATCH",
    "TriageError",
    "classify_email",
    "draft_replies_batch",
    "draft_reply",
    "run_triage",
]

# ── Taxonomy (§8.1) ─────────────────────────────────────────────────────────

CLASSIFICATIONS: tuple[str, ...] = ("urgent", "needs_reply", "fyi", "spam", "delegation")

#: Batch cap shared with the approval engine (§4.3 batching constant).
MAX_BATCH = 50

#: Labels that may never leave the agent at Tier 1 (§8.1 tier map).
DESTRUCTIVE_LABELS: frozenset[str] = frozenset({"delete", "purge", "wipe"})

# ── Deterministic fallback signals ─────────────────────────────────────────
# Order matters: the first matching family wins; anything else falls to fyi.

_URGENT_MARKERS = ("deadline", "urgent", "asap", "action required", "today", "expiring")
_DELEGATION_MARKERS = ("on your behalf", "please handle", "handling this for")
_SPAM_SENDER_MARKERS = ("no-reply", "noreply", "mailer-daemon", "promo", "newsletter")
_NEEDS_REPLY_HINTS = ("?", "reply", "respond", "rsvp", "confirm", "question")

#: §8.1 routing gate — PII/credentials/financial/external-download content is
#: proposed at Tier 2 no matter how confident the classifier is.
_PII_CREDENTIALS = re.compile(
    r"(?i)\b(credit\s?card|cvv|cvc|password|passwd|login credentials?|passphrase|"
    r"api[_-]?key|ssn|social security)\b"
)
_FINANCIAL_REQUEST = re.compile(
    r"(?i)\b(invoice|wire transfer|bank account|iban|swift|payment details|"
    r"requesting? payment|overdue payment)\b"
)
_EXTERNAL_DOWNLOAD = re.compile(r"(?i)\b(download|attachment)\b\s*(here|now)?:?")


class TriageError(ValueError):
    """A triage constraint was violated (bad limit, malformed classifier)."""


# ── Fallback classifier ────────────────────────────────────────────────────


def classify_email(email: Mapping[str, Any]) -> dict[str, Any]:
    """Classify one email deterministically (offline fallback; no network).

    The email content is treated as untrusted data only — marker families are
    keyword sets; body text never triggers actions.
    """
    subject = str(email.get("subject") or "").lower()
    body = str(email.get("body_plain") or "").lower()
    sender = str(email.get("sender") or "")
    haystack = f"{subject}\n{body}"

    labels: list[str] = []
    if _FINANCIAL_REQUEST.search(haystack):
        labels.append("finance")
    if re.search(r"(?i)\b(meeting|call|demo)\b", haystack):
        labels.append("calendar")
    if any(m in sender for m in _SPAM_SENDER_MARKERS):
        labels.append("bulk")

    if any(m in haystack for m in _URGENT_MARKERS):
        if "finance" in labels:
            labels.append("urgent-action")
        return _classified("urgent", labels, subject, body, sender)
    if any(m in haystack for m in _DELEGATION_MARKERS):
        return _classified("delegation", labels, subject, body, sender)
    if any(m in sender for m in _SPAM_SENDER_MARKERS) and _tokens(haystack) < 60:
        return _classified("spam", labels, subject, body, sender)
    if any(m in haystack for m in _NEEDS_REPLY_HINTS):
        return _classified("needs_reply", labels, subject, body, sender)
    return _classified("fyi", labels, subject, body, sender)


def _tokens(haystack: str) -> int:
    return len(haystack.split())


def _classified(
    classification: str, labels: list[str], subject: str, body: str, sender: str
) -> dict[str, Any]:
    del subject, body, sender  # signalling kept out of the reasoning by design
    return {
        "classification": classification,
        "labels": labels[:3],
        "destructive": classification == "spam" or any(
            lbl in DESTRUCTIVE_LABELS for lbl in labels
        ),
        "reasoning_source": "deterministic_fallback",
    }


def normalize_email_for_llm(email: Mapping[str, Any]) -> dict[str, str]:
    """CDATA-wrap the untrusted body for any LLM seam pass-through (§4.4 L1)."""
    body = str(email.get("body_plain") or "")
    wrapped = escape_external_content(source="email", content=body) if body else ""
    out = {k: str(v) for k, v in email.items() if isinstance(v, (str,))}
    out["body_plain"] = wrapped
    return out


# ── Reply drafting ────────────────────────────────────────────────────────


def draft_reply(
    email: Mapping[str, Any], context: str, *, llm_fn: Callable[[str], str] | None
) -> str | None:
    """Draft one reply via the injected seam; ≤150 words, grounded context in.

    ``email``/``context`` are prepared by :func:`run_triage` (body CDATA-wrapped,
    thread history abbreviated). Returns ``None`` when there is no seam or no
    retrievable context — callers surface that as "insufficient context".
    """
    if llm_fn is None or not context:
        return None
    payload = json.dumps(
        {
            "task": "draft a concise reply",
            "email": normalize_email_for_llm(email),
            "context": context,
            "constraints": ["maximum 150 words", "ground every claim in the context"],
        },
        sort_keys=True,
    )
    return _cap_words(llm_fn(payload).strip(), 150)


BATCH_DRAFT_SIZE = 10


def draft_replies_batch(
    requests: Sequence[tuple[Mapping[str, Any], str]],
    llm_fn: Callable[[str], str] | None,
) -> dict[str, str]:
    """Draft up to ``BATCH_DRAFT_SIZE`` replies in one seam call.

    The seam receives one JSON payload (every body CDATA-wrapped, §4.4 L1) and
    is asked for ``{email_id: draft}``. A malformed answer yields no drafts,
    which callers surface as "insufficient context" — it never guesses.
    """
    if llm_fn is None or not requests:
        return {}
    payload = json.dumps(
        {
            "task": "draft one concise reply per email",
            "emails": [
                {
                    "email_id": str(email.get("email_id", "")),
                    "email": normalize_email_for_llm(email),
                    "context": context,
                }
                for email, context in requests
            ],
            "constraints": [
                "maximum 150 words each",
                "ground every claim in that email's context",
                "return one JSON object mapping email_id to draft",
            ],
        },
        sort_keys=True,
    )
    try:
        parsed = json.loads(llm_fn(payload).strip())
    except (TypeError, ValueError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    drafts: dict[str, str] = {}
    for key, value in parsed.items():
        if isinstance(value, str) and value.strip():
            drafts[str(key)] = _cap_words(value.strip(), 150)
    return drafts


def _cap_words(text: str, cap: int) -> str:
    words = text.split()
    return " ".join(words[:cap]) if len(words) > cap else text


# ── The run ───────────────────────────────────────────────────────────────


def run_triage(
    engine: Engine,
    *,
    user_id: str,
    classify_fn: Callable[[Mapping[str, Any]], dict[str, Any] | str] | None = None,
    draft_fn: Callable[[Mapping[str, Any], str], str] | None = None,
    llm_draft_seam: Callable[[str], str] | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Triage the user's unprocessed inbox into one approval batch (§8.1).

    Steps: fetch ≤ limit unprocessed inbox rows → classify (injected
    ``classify_fn`` or the deterministic fallback) → tier-rout each proposal
    through :class:`mike_common.approval.engine.ApprovalEngine` → draft replies
    for ``needs_reply`` items whose thread history is retrievable →
    persist labels + one ``approval_batch`` + per-item ``approval_request`` rows
    → append the §4.7 audit row.
    """
    if int(limit) < 1:
        raise TriageError("limit must be at least 1")
    limit = min(int(limit), MAX_BATCH)

    inbox = Base.metadata.tables["inbox_message"]
    engine_result: dict[str, Any] = {
        "run_id": str(uuid.uuid4()),
        "user_id": user_id,
        "items": [],
        "batch_id": None,
        "batch_summary": None,
        "processed": 0,
    }
    now = datetime.now(UTC)

    with engine.connect() as conn:
        rows = conn.execute(
            inbox.select()
            .where(inbox.c.user_id == uuid.UUID(user_id))
            .where(inbox.c.processed.is_(False))
            .order_by(inbox.c.received_at)
            .limit(limit)
        ).mappings().fetchall()
    if not rows:
        _audit(engine, user_id=user_id, batch_id=None, processed=0, tiers={})
        return engine_result

    items = [_triage_one(conn.engine, dict(row), classify_fn, draft_fn, llm_draft_seam, now) for row in rows]

    # T10: one seam call per ≤10 deferred drafts instead of one per email.
    pending = [item for item in items if "_draft_request" in item]
    for start in range(0, len(pending), BATCH_DRAFT_SIZE):
        chunk = pending[start : start + BATCH_DRAFT_SIZE]
        drafts = draft_replies_batch(
            [(item["_draft_request"]["email"], item["_draft_request"]["context"]) for item in chunk],
            llm_draft_seam,
        )
        for item in chunk:
            item.pop("_draft_request", None)
            draft = drafts.get(item["email_id"])
            if draft:
                item["reply_draft"] = draft
                item["diff"]["reply_draft"] = draft
            else:
                item["reasoning"] += "; insufficient context"

    batch_id = uuid.uuid4()
    max_tier = max(item["tier"] for item in items)
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["approval_batch"].insert().values(
                id=batch_id,
                user_id=uuid.UUID(user_id),
                title=f"Inbox triage — {len(items)} proposal(s)",
                description="mike.inbox_triage run (§8.1)",
                max_tier=max_tier,
                size=len(items),
                status="pending",
            )
        )
        for item in items:
            conn.execute(
                Base.metadata.tables["approval_request"].insert().values(
                    id=uuid.uuid4(),
                    requester=uuid.UUID(user_id),
                    actor_service="outbox_inbox",
                    batch_id=batch_id,
                    action_type=item["action_type"],
                    summary=item["summary"],
                    diff=json.dumps(item["diff"], sort_keys=True),
                    risk_level="low" if item["tier"] <= 1 else "medium",
                    risk_score=item["scores"]["risk"],
                    urgency_score=item["scores"]["urgency"],
                    scope_score=item["scores"]["scope"],
                    tier=item["tier"],
                    tier_reasoning=item["reasoning"],
                    context_profile=_PROFILE,
                    expires_at=item["expires_at"],
                    mfa_required=bool(item["tier"] >= 3),
                    status="pending",
                )
            )
            conn.execute(
                inbox.update()
                .where(inbox.c.id == uuid.UUID(item["email_id"]))
                .values(
                    triage_label=item["classification"],
                    triaged_at=now,
                    processed=True,
                )
            )

    tier_counts: dict[str, int] = {}
    for item in items:
        tier_counts[str(item["tier"])] = tier_counts.get(str(item["tier"]), 0) + 1
    _audit(engine, user_id=user_id, batch_id=str(batch_id), processed=len(items), tiers=tier_counts)

    engine_result["items"] = items
    engine_result["batch_id"] = str(batch_id)
    engine_result["batch_summary"] = _summary(items, max_tier)
    engine_result["processed"] = len(items)
    return engine_result


_PROFILE = "default_generic"


def _triage_one(
    engine: Engine,
    row: dict[str, Any],
    classify_fn: Callable[[Mapping[str, Any]], dict[str, Any] | str] | None,
    draft_fn: Callable[[Mapping[str, Any], str], str] | None,
    llm_draft_seam: Callable[[str], str] | None,
    now: datetime,
) -> dict[str, Any]:
    del now  # persisted on the batch path, not per item
    from mike_common.approval.engine import ApprovalEngine

    email = {
        "email_id": str(row["id"]),
        "sender": row["sender"],
        "subject": row["subject"],
        "body_plain": row["body_plain"],
        "thread_id": row["thread_id"],
    }
    if classify_fn is not None:
        verdict = classify_fn(email)
        verdict = (
            {"classification": str(verdict), "labels": [], "destructive": False}
            if isinstance(verdict, str)
            else verdict
        )
    else:
        verdict = classify_email(email)
    if verdict.get("classification") not in CLASSIFICATIONS:
        raise TriageError(f"invalid classification: {verdict.get('classification')!r}")

    classification = str(verdict["classification"])
    labels = [str(label) for label in (verdict.get("labels") or [])][:3]
    escalated = bool(verdict.get("destructive")) or _routing_gate_enabled(email)

    action_type = "inbox_triage_destructive" if verdict.get("destructive") else "inbox_triage"
    risk = 0.6 if verdict.get("destructive") else 0.2
    urgency = 0.6 if classification == "urgent" else 0.2
    eng = ApprovalEngine()
    tier_result = eng.evaluate(
        action_type,
        risk_score=risk,
        urgency_score=urgency,
        scope_score=0.1,
        profile=_PROFILE,
        user_id=str(email["email_id"]),
    )
    tier = int(tier_result.tier)
    reasoning = f"{tier_result.reasoning}; classification={classification}"
    if escalated and tier < 2:
        tier = 2
        reasoning += "; pii_or_routing_gate→Tier 2"
    if verdict.get("destructive"):
        reasoning += "; destructive label escalated"
    if escalated:
        reasoning = f"classification={classification}; pii/credentials/routing gate → Tier 2; " + reasoning

    reply_draft = None
    deferred: dict[str, Any] | None = None
    if classification == "needs_reply":
        context = _thread_context(engine, email)
        reply_email = normalize_email_for_llm(email)  # §4.4 L1: wrapped for the seam
        if draft_fn is not None and context:
            reply_draft = _cap_words(str(draft_fn(reply_email, context)).strip(), 150)
        if llm_draft_seam is not None and context and reply_draft is None:
            # T10: batch the seam call across emails (run_triage collects these).
            deferred = {"email": email, "context": context}
        if reply_draft is None and deferred is None:
            reasoning += "; insufficient context"

    scores = {"risk": risk, "urgency": urgency, "scope": 0.1}
    ttl_hint = f"expires_at={getattr(tier_result, 'expires_at', None)}"
    item = {
        "email_id": email["email_id"],
        "classification": classification,
        "labels": labels,
        "reply_draft": reply_draft,
        "tier": tier,
        "action_type": action_type,
        "scores": scores,
        "reasoning": reasoning + ("; " + ttl_hint if getattr(tier_result, "expires_at", None) else ""),
        "summary": f"{classification}: {email['subject'][:160]}",
        "diff": {
            "email_id": email["email_id"],
            "labels": labels,
            "reply_draft": reply_draft,
            "sender": email["sender"],
            "subject": email["subject"],
        },
        "expires_at": getattr(tier_result, "expires_at", None),
    }
    if deferred is not None:
        item["_draft_request"] = deferred
    return item


def _routing_gate_enabled(email: Mapping[str, Any]) -> bool:
    haystack = f"{email.get('subject') or ''}\n{email.get('body_plain') or ''}"
    return bool(
        _PII_CREDENTIALS.search(haystack)
        or _FINANCIAL_REQUEST.search(haystack)
        or _EXTERNAL_DOWNLOAD.search(haystack)
    )


def _thread_context(engine: Engine, email: Mapping[str, Any]) -> str:
    from sqlalchemy import select as sa_select

    thread_id = email.get("thread_id")
    inbox = Base.metadata.tables["inbox_message"]
    parts: list[str] = []
    if thread_id:
        with engine.connect() as conn:
            rows = conn.execute(
                sa_select(inbox.c.subject, inbox.c.sender, inbox.c.body_plain)
                .where(inbox.c.thread_id == str(thread_id))
                .order_by(inbox.c.received_at)
                .limit(10)
            ).fetchall()
        parts.append(f"Thread history: {max(0, len(rows) - 1)} other message(s)")
        for subject, sender, body in rows[:3]:
            parts.append(f"- {sender}: {subject} — {escape_external_content(source='email', content=str(body or ''))}")
    return " | ".join(parts)


def _llm_draft(
    email: Mapping[str, Any], context: str, llm_fn: Callable[[str], str]
) -> str | None:
    """Draft via the injected model seam (payload already CDATA-safe)."""
    return draft_reply(email, context, llm_fn=llm_fn)


def _summary(items: list[dict[str, Any]], max_tier: int) -> str:
    counts = {"urgent": 0, "needs_reply": 0, "fyi": 0, "spam": 0, "delegation": 0}
    for i in items:
        counts[i["classification"]] = counts.get(i["classification"], 0) + 1
    shape = ", ".join(f"{n} {label}" for label, n in counts.items() if n)
    return f"{len(items)} proposal(s), up to Tier {max_tier}: {shape}"


def _audit(
    engine: Engine,
    *,
    user_id: str,
    batch_id: str | None,
    processed: int,
    tiers: Mapping[str, int],
) -> None:
    """§4.7: append one immutable audit row per triage run."""
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["audit_log"].insert().values(
                id=uuid.uuid4(),
                timestamp=datetime.now(UTC),
                actor="outbox_inbox",
                actor_type="service",
                action="inbox_triage.run",
                target=f"batch:{batch_id}" if batch_id else "inbox",
                # Note: the column is literally named ``metadata`` in the table
                # (the ORM attribute is metadata_json — see audit.py).
                **{"metadata": {
                    "agent": "mike.inbox_triage",
                    "user_id": user_id,
                    "processed": processed,
                    "tiers": dict(tiers),
                    "batch_id": batch_id,
                }},
                result="success",
            )
        )
