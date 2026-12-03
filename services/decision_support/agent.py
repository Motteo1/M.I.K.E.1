"""§8.6 Decision Support Agent (``mike.decision_support``, P7-T06).

Structures what the Principal already knows about a decision; it never decides
for them. Four local evidence sources — Knowledge Bank (including prior
``type: decision`` notes), related tasks and their states, conversation memory,
and the caller's own audit history — are surfaced per option alongside the
gaps. Tone is Socratic and non-directive: no "you should", no recommendation;
an optional LLM perspective is clearly labelled as one perspective among many.

Pure analysis: the only state change is the ``decision_memo_save`` Tier 1
proposal. No task, calendar or email proposals are ever created. Works fully
offline (everything is local); the LLM seam is optional.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Engine

_TRIGGERS = (
    "should i",
    "should we",
    "help me decide",
    "what are my options",
    "decide between",
    "decision:",
)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9-]{3,}")
_STOP = {
    "should",
    "between",
    "decide",
    "decision",
    "help",
    "options",
    "option",
    "about",
    "with",
    "that",
    "this",
    "what",
    "have",
    "into",
    "from",
    "your",
}
_PROFILE = "default_generic"
_EVIDENCE_LIMIT = 8


class DecisionError(Exception):
    """Raised for invalid decision requests."""


def detect_decision_trigger(text: str) -> str | None:
    """Chat keyword heuristic → the decision question, or None (§8.6)."""
    cleaned = " ".join(str(text or "").strip().split())
    lowered = cleaned.lower()
    if any(phrase in lowered for phrase in _TRIGGERS):
        return cleaned or None
    return None


def _tokens(text: str) -> set[str]:
    return {token for token in _TOKEN.findall(str(text or "").lower()) if token not in _STOP}


def extract_options(question: str, explicit: list[str] | None = None) -> list[str]:
    """Explicit list, ``A vs B`` split, or a do / do-not pair for "should I"."""
    if explicit:
        return [option.strip() for option in explicit if option.strip()]
    cleaned = " ".join(question.split()).strip(" ?.")
    lowered = cleaned.lower()
    for prefix in ("decision:", "help me decide between", "help me decide", "decide between"):
        if lowered.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip(" :,-").strip()
            lowered = cleaned.lower()
            break
    for separator in (" vs ", " versus "):
        if separator in lowered:
            index = lowered.index(separator)
            left = cleaned[:index].strip(" ?.")
            right = cleaned[index + len(separator):].strip(" ?.")
            return [left, right]
    if lowered.startswith("should i "):
        action = cleaned[len("should i "):].strip(" ?.")
        return [f"Proceed: {action}", "Keep things as they are"]
    if " or " in lowered:
        index = lowered.index(" or ")
        left = cleaned[:index].strip(" ?.")
        right = cleaned[index + 4:].strip(" ?.")
        if left and right:
            return [left, right]
    return [cleaned, "Keep things as they are"]



def _topics(engine: Engine, *, user_id: str, question: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    from sqlalchemy import select

    from mike_common.db import Base

    tokens = _tokens(question)
    table = Base.metadata.tables["knowledge_item"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.title, table.c.path, table.c.type, table.c.tags, table.c.project)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.status == "active")
            .limit(500)
        ).fetchall()
    knowledge: list[dict[str, str]] = []
    decisions: list[dict[str, str]] = []
    for title, path, item_type, tags, project in rows:
        haystack = " ".join([str(title or ""), " ".join(tags or []), str(project or "")]).lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        ref = {"title": str(title), "path": str(path), "type": str(item_type)}
        knowledge.append(ref)
        if str(item_type) == "decision":
            decisions.append(ref)
    return knowledge[:_EVIDENCE_LIMIT], decisions[:_EVIDENCE_LIMIT]


def _tasks(engine: Engine, *, user_id: str, question: str) -> list[dict[str, str]]:
    from sqlalchemy import select

    from mike_common.db import Base

    tokens = _tokens(question)
    table = Base.metadata.tables["task"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.title, table.c.status)
            .where(table.c.user_id == uuid.UUID(user_id))
            .limit(500)
        ).fetchall()
    found: list[dict[str, str]] = []
    for title, status in rows:
        if tokens and not any(token in str(title or "").lower() for token in tokens):
            continue
        found.append({"title": str(title), "status": str(status)})
    return found[:_EVIDENCE_LIMIT]


def _conversations(engine: Engine, *, user_id: str, question: str) -> list[dict[str, str]]:
    from sqlalchemy import select

    from mike_common.db import Base

    tokens = _tokens(question)
    conv_table = Base.metadata.tables["conversation"]
    msg_table = Base.metadata.tables["conversation_message"]
    with engine.connect() as conn:
        conversations = conn.execute(
            select(conv_table.c.id, conv_table.c.title, conv_table.c.last_message_at)
            .where(conv_table.c.user_id == uuid.UUID(user_id))
            .limit(200)
        ).fetchall()
        messages = conn.execute(
            select(msg_table.c.conversation_id, msg_table.c.content).limit(2000)
        ).fetchall()
    by_conversation: dict[uuid.UUID, list[str]] = {}
    for conversation_id, content in messages:
        by_conversation.setdefault(conversation_id, []).append(str(content or ""))
    found: list[dict[str, str]] = []
    for conversation_id, title, last_message_at in conversations:
        title_text = str(title or "")
        haystack = " ".join([title_text, *by_conversation.get(conversation_id, [])]).lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        found.append(
            {
                "title": title_text or "(untitled conversation)",
                "last_message_at": last_message_at.isoformat() if last_message_at else "",
            }
        )
    return found[:_EVIDENCE_LIMIT]


def _audit(engine: Engine, *, user_id: str, question: str) -> list[dict[str, str]]:
    from sqlalchemy import select

    from mike_common.db import Base

    tokens = _tokens(question)
    user_table = Base.metadata.tables["user"]
    with engine.connect() as conn:
        username = conn.execute(
            select(user_table.c.username).where(user_table.c.id == uuid.UUID(user_id))
        ).scalar_one_or_none()
        if username is None:
            return []
        audit = Base.metadata.tables["audit_log"]
        rows = conn.execute(
            select(audit.c.action, audit.c.target, audit.c.result, audit.c["metadata"])
            .where(audit.c.actor == str(username))
            .limit(500)
        ).fetchall()
    found: list[dict[str, str]] = []
    for action, target, result, metadata in rows:
        haystack = f"{action} {target} {json.dumps(metadata or {})}".lower()
        if tokens and not any(token in haystack for token in tokens):
            continue
        found.append({"action": str(action), "target": str(target), "result": str(result)})
    return found[:_EVIDENCE_LIMIT]


def _gaps(evidence: dict[str, list[dict[str, str]]]) -> list[str]:
    gaps: list[str] = []
    if not evidence["knowledge"]:
        gaps.append(
            "No notes in your Knowledge Bank cover this decision — this analysis rests "
            "only on tasks, conversations and audit history."
        )
    if not evidence["tasks"]:
        gaps.append("No related tasks were found, so past execution is not represented.")
    if not evidence["conversations"]:
        gaps.append("No prior conversation about this decision was found.")
    if not evidence["audit"]:
        gaps.append("No audit history matches this decision area.")
    gaps.append("What outcome would make one option clearly better is not recorded.")
    return gaps


def _memo(
    *,
    question: str,
    options: list[str],
    evidence: dict[str, list[dict[str, str]]],
    gaps: list[str],
    perspective: str | None,
) -> str:
    lines = [f"# Decision memo — {question}", "", f"**Decision:** {question}", "", "## Options"]
    for index, option in enumerate(options, start=1):
        lines.append(f"{index}. {option}")
    lines += ["", "## What you already know"]
    lines.append("### Knowledge Bank")
    if evidence["knowledge"]:
        for ref in evidence["knowledge"]:
            suffix = " (prior decision)" if ref["type"] == "decision" else ""
            lines.append(f"- {ref['title']} — {ref['path']}{suffix}")
    else:
        lines.append("- No notes in your Knowledge Bank cover this decision.")
    lines.append("### Tasks")
    if evidence["tasks"]:
        lines += [f"- {task['title']} — {task['status']}" for task in evidence["tasks"]]
    else:
        lines.append("- No related tasks.")
    lines.append("### Conversations")
    if evidence["conversations"]:
        lines += [f"- {conversation['title']}" for conversation in evidence["conversations"]]
    else:
        lines.append("- No related conversations.")
    lines.append("### Audit history")
    if evidence["audit"]:
        lines += [
            f"- {entry['action']} → {entry['target']} ({entry['result']})"
            for entry in evidence["audit"]
        ]
    else:
        lines.append("- No matching audit history.")
    lines += ["", "## Gaps"]
    lines += [f"- {gap}" for gap in gaps]
    lines += ["", "## If you want a fresh perspective"]
    if perspective:
        lines.append("**LLM perspective, not a recommendation:**")
        lines.append("")
        lines.append(perspective.strip())
    else:
        lines.append(
            "Ask for a fresh perspective to have a model outline pros and cons for each "
            "option. It is one perspective, not a recommendation."
        )
    lines += [
        "",
        (
            "These are the materials you already have. Each option is described by what "
            "it contains and what it touches; the choice remains yours."
        ),
    ]
    return "\n".join(lines)


def _persist(
    engine: Engine,
    *,
    user_id: str,
    question: str,
    options: list[str],
    evidence: dict[str, list[dict[str, str]]],
    gaps: list[str],
    memo_md: str,
    approval_id: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID:
    from mike_common.db import Base

    session_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["decision_session"].insert().values(
                id=session_id,
                user_id=uuid.UUID(user_id),
                question=question,
                options_json=options,
                evidence_json=evidence,
                gaps_json=gaps,
                memo_md=memo_md,
                status="complete",
                approval_id=approval_id,
                created_at=now,
                updated_at=now,
            )
        )
    return session_id


def _propose_save(
    engine: Engine, *, user_id: str, question: str, session_id: uuid.UUID, now: datetime
) -> uuid.UUID:
    from mike_common.approval.engine import ApprovalEngine
    from mike_common.db import Base

    tier_result = ApprovalEngine().evaluate(
        "decision_memo_save",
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
                actor_service="decision_support",
                action_type="decision_memo_save",
                summary=f"Save decision memo: {question[:160]}",
                diff=json.dumps(
                    {"session_id": str(session_id), "question": question}, sort_keys=True
                ),
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.1,
                scope_score=0.1,
                tier=int(tier_result.tier),
                tier_reasoning=f"{tier_result.reasoning}; decision memo save proposal",
                context_profile=_PROFILE,
                expires_at=getattr(tier_result, "expires_at", None) or now + timedelta(days=7),
                status="pending",
            )
        )
    return approval_id


def run_decision_support(
    engine: Engine,
    *,
    user_id: str,
    question: str,
    options: list[str] | None = None,
    llm_fn: Callable[[str], str] | None = None,
    want_perspective: bool = False,
    now: datetime | None = None,
    propose_save: bool = True,
) -> dict[str, Any]:
    """Gather local evidence, compose the non-directive memo, persist + propose."""
    reference = now or datetime.now(UTC)
    question = " ".join(str(question or "").split()).strip()
    if len(question) < 8:
        raise DecisionError("question is too short")
    extracted = extract_options(question, options)

    knowledge, prior_decisions = _topics(engine, user_id=user_id, question=question)
    evidence = {
        "knowledge": knowledge,
        "prior_decisions": prior_decisions,
        "tasks": _tasks(engine, user_id=user_id, question=question),
        "conversations": _conversations(engine, user_id=user_id, question=question),
        "audit": _audit(engine, user_id=user_id, question=question),
    }
    gaps = _gaps(evidence)

    perspective: str | None = None
    if want_perspective and llm_fn is not None:
        prompt = (
            "Outline pros and cons for each option below. Be balanced; do not recommend. "
            f"Question: {question}\nOptions: " + "; ".join(extracted)
        )
        perspective = str(llm_fn(prompt) or "").strip() or None

    memo_md = _memo(
        question=question,
        options=extracted,
        evidence=evidence,
        gaps=gaps,
        perspective=perspective,
    )
    session_id = _persist(
        engine,
        user_id=user_id,
        question=question,
        options=extracted,
        evidence=evidence,
        gaps=gaps,
        memo_md=memo_md,
        approval_id=None,
        now=reference,
    )
    approval: uuid.UUID | None = (
        _propose_save(
            engine, user_id=user_id, question=question, session_id=session_id, now=reference
        )
        if propose_save
        else None
    )
    if approval is not None:
        from mike_common.db import Base

        with engine.begin() as conn:
            conn.execute(
                Base.metadata.tables["decision_session"]
                .update()
                .where(Base.metadata.tables["decision_session"].c.id == session_id)
                .values(approval_id=approval)
            )
    return {
        "session_id": str(session_id),
        "question": question,
        "options": extracted,
        "evidence": evidence,
        "gaps": gaps,
        "memo_md": memo_md,
        "perspective": perspective,
        "saved_kb_id": None,
        "approval_id": str(approval) if approval else None,
    }


__all__ = [
    "DecisionError",
    "detect_decision_trigger",
    "extract_options",
    "run_decision_support",
]
