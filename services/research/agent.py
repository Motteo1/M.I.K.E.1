"""§8.5 Research Agent (``mike.research``, P7-T05).

On-demand investigative research with an evidence-first memo:

1. decompose the question into 3-5 sub-queries (injected LLM seam, or a
   deterministic expansion),
2. run rounds of search through an injected `search_fn` seam (production wires
   it to the search_notification internal API; tests use fakes),
3. stop early once the marginal gain drops below 20% new facts,
4. cross-reference the Principal's own Knowledge Bank notes,
5. flag contradictions instead of smoothing them over,
6. compose the memo and propose a Tier 1 `research_memo_save` — never save.

External snippets are untrusted: each one is CDATA-wrapped (§4.4 Layer 1)
before any model prompt, and instructions inside them are never followed.
Offline (`search_fn` None): KB-only synthesis with an explicit banner, no
search calls at all.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from mike_common.security.prompt_injection import escape_external_content

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.engine import Engine

OFFLINE_BANNER = "Offline mode: sources from your existing notes only"
MIN_SUB_QUERIES = 3
MAX_SUB_QUERIES = 5
MAX_ROUNDS = 5
GAIN_THRESHOLD = 0.2
MAX_FINDINGS = 30
KB_REF_LIMIT = 5
_PROFILE = "default_generic"

_TRIGGER_PREFIXES = (
    "research ",
    "investigate ",
    "look into ",
    "what's the state of ",
    "what is the state of ",
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_NEGATION = re.compile(r"\b(not|no|never|isn't|aren't|doesn't|don't|cannot)\b", re.I)
_TOKEN = re.compile(r"[a-z0-9][a-z0-9-]{3,}")


class ResearchError(Exception):
    """Raised for invalid research requests."""


def detect_research_trigger(text: str) -> str | None:
    """Chat prefix heuristic → the research question, or None (§8.5)."""
    cleaned = " ".join(str(text or "").strip().split())
    lowered = cleaned.lower()
    for prefix in _TRIGGER_PREFIXES:
        if lowered.startswith(prefix):
            question = cleaned[len(prefix):].strip(" :,-")
            return question or None
    return None


def normalize_snippet(text: str) -> str:
    """§4.4 L1: external snippet as untrusted CDATA-wrapped data."""
    return escape_external_content(source="web", content=str(text or ""))


def decompose_question(question: str, llm_fn: Callable[[str], str] | None = None) -> list[str]:
    """3-5 sub-queries; deterministic when no model is wired in."""
    base = " ".join(str(question or "").split()).strip(" ?")
    if not base:
        raise ResearchError("question is empty")
    if llm_fn is not None:
        prompt = (
            "Split this research question into 3-5 focused search queries, one per "
            f"line, no numbering:\n{normalize_snippet(base)}"
        )
        parsed = _parse_lines(llm_fn(prompt))
        if parsed:
            return parsed[:MAX_SUB_QUERIES]
    candidates = [
        base,
        f"{base} evidence",
        f"{base} alternatives",
        f"{base} risks",
        f"{base} recent developments",
    ]
    queries: list[str] = []
    for candidate in candidates:
        if candidate not in queries:
            queries.append(candidate)
    return queries[:MAX_SUB_QUERIES]


def _parse_lines(text: str) -> list[str]:
    queries: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip().lstrip("-*0123456789.) ").strip()
        if line and line not in queries:
            queries.append(line)
    return queries


def _justification(snippet: str) -> str:
    sentences = [s.strip() for s in _SENTENCE_SPLIT.split(snippet.strip()) if s.strip()]
    return sentences[0][:200] if sentences else "Source provides background."


def _follow_up_queries(queries: list[str], llm_fn: Callable[[str], str] | None) -> list[str]:
    if llm_fn is not None:
        prompt = (
            "Given these searches, name up to two follow-up queries for remaining gaps, "
            "one per line:\n" + "\n".join(normalize_snippet(q) for q in queries)
        )
        parsed = _parse_lines(llm_fn(prompt))
        if parsed:
            return parsed[:2]
    return [f"{query} details" for query in queries[:2]]


def _negated(snippet: str) -> bool:
    return bool(_NEGATION.search(snippet))


def _contradictions(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for index, left in enumerate(findings):
        left_tokens = set(_TOKEN.findall(left["snippet_raw"].lower()))
        for right in findings[index + 1:]:
            shared = left_tokens & set(_TOKEN.findall(right["snippet_raw"].lower()))
            if not shared:
                continue
            if _negated(left["snippet_raw"]) == _negated(right["snippet_raw"]):
                continue
            found.append(
                {
                    "topic": sorted(shared)[0],
                    "left": {"url": left["url"], "snippet": left["snippet_raw"]},
                    "right": {"url": right["url"], "snippet": right["snippet_raw"]},
                }
            )
            break
    return found


def _kb_refs(engine: Engine, *, user_id: str, question: str) -> list[dict[str, str]]:
    from sqlalchemy import select

    from mike_common.db import Base

    tokens = set(_TOKEN.findall(question.lower()))
    table = Base.metadata.tables["knowledge_item"]
    with engine.connect() as conn:
        rows = conn.execute(
            select(table.c.title, table.c.path, table.c.tags, table.c.project)
            .where(table.c.user_id == uuid.UUID(user_id))
            .where(table.c.status == "active")
            .limit(500)
        ).fetchall()
    refs: list[dict[str, str]] = []
    for title, path, tags, project in rows:
        haystack = " ".join([str(title or ""), " ".join(tags or []), str(project or "")]).lower()
        if any(token in haystack for token in tokens):
            refs.append({"title": str(title), "path": str(path)})
    return refs[:KB_REF_LIMIT]


def _memo(
    *,
    question: str,
    findings: list[dict[str, Any]],
    contradictions: list[dict[str, Any]],
    kb_refs: list[dict[str, str]],
    open_questions: list[str],
    offline: bool,
) -> str:
    lines = [f"# Research memo — {question}", "", f"**Question restated:** {question}", ""]
    lines.append("## Key findings")
    if offline:
        lines.append(f"- {OFFLINE_BANNER}.")
    elif findings:
        for finding in findings:
            lines.append(
                f"- **{finding['title']}** — {finding['justification']} "
                f"(source: {finding['url']})"
            )
    else:
        lines.append("- No sources were collected; nothing is asserted.")
    lines += ["", "## Contradictions"]
    if contradictions:
        for item in contradictions:
            lines.append(
                f"- **{item['topic']}**: sources disagree — {item['left']['url']} says "
                f"\"{item['left']['snippet']}\"; {item['right']['url']} says "
                f"\"{item['right']['snippet']}\"."
            )
    else:
        lines.append("- No contradictions detected among the collected sources.")
    lines += ["", "## What the Principal already knew"]
    if kb_refs:
        lines += [f"- {ref['title']} ({ref['path']})" for ref in kb_refs]
    else:
        lines.append("- No existing notes overlap this question.")
    lines += ["", "## Open questions"]
    if open_questions:
        lines += [f"- {question_text}" for question_text in open_questions]
    else:
        lines.append("- What would change the conclusion if new evidence appeared?")
    lines += [
        "",
        (
            "Sources are listed, not endorsed: the findings above restate what each "
            "source says, and any conclusion drawn from them is the Principal's."
        ),
    ]
    return "\n".join(lines)


def _persist(
    engine: Engine,
    *,
    user_id: str,
    question: str,
    rounds: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    memo_md: str,
    approval_id: uuid.UUID | None,
    now: datetime,
) -> uuid.UUID:
    from mike_common.db import Base

    session_id = uuid.uuid4()
    stored_findings = [
        {key: value for key, value in finding.items() if key != "snippet_raw"}
        for finding in findings
    ]
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["research_session"].insert().values(
                id=session_id,
                user_id=uuid.UUID(user_id),
                question=question,
                rounds_json=json.dumps(rounds, sort_keys=True),
                findings_json=json.dumps(stored_findings, sort_keys=True),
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
        "research_memo_save",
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
                actor_service="research",
                action_type="research_memo_save",
                summary=f"Save research memo: {question[:160]}",
                diff=json.dumps(
                    {"session_id": str(session_id), "question": question}, sort_keys=True
                ),
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.1,
                scope_score=0.1,
                tier=int(tier_result.tier),
                tier_reasoning=f"{tier_result.reasoning}; research memo save proposal",
                context_profile=_PROFILE,
                expires_at=getattr(tier_result, "expires_at", None)
                or now + timedelta(days=7),
                status="pending",
            )
        )
    return approval_id


def run_research(
    engine: Engine,
    *,
    user_id: str,
    question: str,
    search_fn: Callable[[str], list[dict[str, Any]]] | None = None,
    llm_fn: Callable[[str], str] | None = None,
    now: datetime | None = None,
    propose_save: bool = True,
) -> dict[str, Any]:
    """Run the (possibly offline) research flow and persist the session."""
    reference = now or datetime.now(UTC)
    question = " ".join(str(question or "").split()).strip()
    if len(question) < 8:
        raise ResearchError("question is too short")
    offline = search_fn is None
    sub_queries = decompose_question(question, llm_fn=llm_fn)

    findings: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    rounds: list[dict[str, Any]] = []
    pending = sub_queries
    unanswered: list[str] = []
    for round_no in range(1, MAX_ROUNDS + 1):
        if offline or not pending:
            break
        finder = search_fn
        assert finder is not None  # offline already returned above
        results: list[dict[str, Any]] = []
        for query in pending:
            results.extend(finder(query) or [])
        new_facts = 0
        for item in results:
            url = str(item.get("url") or "").strip()
            if not url or url in seen_urls or len(findings) >= MAX_FINDINGS:
                continue
            seen_urls.add(url)
            raw = str(item.get("snippet") or "")
            findings.append(
                {
                    "title": str(item.get("title") or url),
                    "url": url,
                    "snippet": normalize_snippet(raw),
                    "snippet_raw": raw,
                    "justification": _justification(raw),
                    "source": str(item.get("source") or "web"),
                }
            )
            new_facts += 1
        gain = new_facts / len(results) if results else 0.0
        rounds.append(
            {"round": round_no, "queries": list(pending), "new_facts": new_facts, "gain": gain}
        )
        if new_facts == 0 or gain < GAIN_THRESHOLD:
            break
        pending = _follow_up_queries(pending, llm_fn)

    covered_tokens = " ".join(f["snippet_raw"].lower() for f in findings)
    for query in sub_queries:
        if not any(token in covered_tokens for token in _TOKEN.findall(query.lower())):
            unanswered.append(f"Still open: no source covered \"{query}\" after two rounds.")
    if offline:
        unanswered.insert(0, "Offline: run this again with search access for external sources.")
    open_questions = unanswered[:4] or ["What evidence would change the answer?"]

    kb_refs = _kb_refs(engine, user_id=user_id, question=question)
    contradictions = _contradictions(findings)
    memo_md = _memo(
        question=question,
        findings=findings,
        contradictions=contradictions,
        kb_refs=kb_refs,
        open_questions=open_questions,
        offline=offline,
    )

    session_id = _persist(
        engine,
        user_id=user_id,
        question=question,
        rounds=rounds,
        findings=findings,
        memo_md=memo_md,
        approval_id=None,
        now=reference,
    )
    saved_approval: uuid.UUID | None = (
        _propose_save(
            engine, user_id=user_id, question=question, session_id=session_id, now=reference
        )
        if propose_save
        else None
    )
    if saved_approval is not None:
        from mike_common.db import Base

        with engine.begin() as conn:
            conn.execute(
                Base.metadata.tables["research_session"]
                .update()
                .where(Base.metadata.tables["research_session"].c.id == session_id)
                .values(approval_id=saved_approval)
            )
    return {
        "session_id": str(session_id),
        "question": question,
        "rounds": rounds,
        "findings": [
            {key: value for key, value in finding.items() if key != "snippet_raw"}
            for finding in findings
        ],
        "contradictions": contradictions,
        "kb_refs": kb_refs,
        "memo_md": memo_md,
        "offline": offline,
        "saved_kb_id": None,
        "approval_id": str(saved_approval) if saved_approval else None,
    }


__all__ = [
    "GAIN_THRESHOLD",
    "MAX_ROUNDS",
    "OFFLINE_BANNER",
    "ResearchError",
    "decompose_question",
    "detect_research_trigger",
    "normalize_snippet",
    "run_research",
]
