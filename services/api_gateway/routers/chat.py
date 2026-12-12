"""Chat router: POST /api/v1/chat, conversation list and detail."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, model_validator

from mike_common.db import Base
from services.api_gateway.schemas import ToolCall  # noqa: TC001 - runtime pydantic model
from services.knowledge_bank.schemas import KnowledgeSearchResult  # noqa: TC001 - runtime pydantic model

from ..dependencies import CurrentUser, get_current_user
from ..llm import ChatLLMError, build_messages, history_turns_from_env

router = APIRouter(
    prefix="/api/v1",
    tags=["chat"],
    dependencies=[Depends(get_current_user)],
)


# ── Request/Response Models ─────────────────────────────────────────────────


class AttachmentRef(BaseModel):
    """§3.4: exactly one attachment source per ref (knowledge item,
    upload-staging id, or inline text)."""

    knowledge_item_id: uuid.UUID | None = None
    file_upload_staging_id: uuid.UUID | None = None
    inline_text: str | None = None

    @model_validator(mode="after")
    def _at_most_one_source(self) -> AttachmentRef:
        provided = [
            v
            for v in (self.knowledge_item_id, self.file_upload_staging_id, self.inline_text)
            if v is not None
        ]
        if len(provided) > 1:
            raise ValueError("attachment must set at most one source")
        return self


class ChatRequest(BaseModel):
    message: str
    conversation_id: str | None = None
    attachments: list[AttachmentRef] = []
    channel: str = "ui"
    function_calling_enabled: bool = True
    force_offline: bool = False  # §1.1 air-gapped degradation flag


class ChatResponse(BaseModel):
    reply: str
    conversation_id: uuid.UUID | str
    message_id: uuid.UUID | str | None = None
    tool_calls: list[ToolCall] = []
    pending_approval_refs: list[str] = []  # approval ids awaiting user action
    sources: list[KnowledgeSearchResult] = []
    tokens_used: int | None = None
    latency_ms: int | None = None
    offline_mode: bool = False


class ConversationSummaryRequest(BaseModel):
    """§3.4: POST /conversations/{id}/summarize body."""

    conversation_id: uuid.UUID
    save_as_auto_discovered: bool = True


class ConversationSummary(BaseModel):
    id: str
    title: str | None = None
    message_count: int = 0
    started_at: str | None = None
    last_message_at: str | None = None


class MessageResponse(BaseModel):
    id: str
    role: str
    content: str
    channel: str
    created_at: str | None = None


class ConversationDetail(ConversationSummary):
    messages: list[MessageResponse] = []


# ── Helpers ─────────────────────────────────────────────────────────────────


def _get_session_factory(request: Request) -> Any:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise RuntimeError("DB session factory not initialized")
    return factory


def _user_uuid(current_user: dict[str, str]) -> uuid.UUID | None:
    """Conversation tables are user-owned; an unparsable sub owns nothing."""
    try:
        return uuid.UUID(current_user.get("sub", ""))
    except ValueError:
        return None


_LLM_UNAVAILABLE = (
    "The local language model is unavailable right now, so I can't answer that yet. "
    "Your message was saved; please try again shortly."
)

# ── Endpoints ───────────────────────────────────────────────────────────────


@router.post("/chat", response_model=ChatResponse)
def send_chat(
    body: ChatRequest,
    request: Request,
    current_user: CurrentUser,
) -> ChatResponse:
    """Send a chat message and answer it with the local model.

    Deterministic agent triggers (research, decision support, weekly review,
    reflection) are tried first; anything they do not claim goes to the local
    LLM with the conversation's recent history. If the model is unavailable the
    turn still succeeds with an honest notice and is persisted (§2.9
    conversation memory, Enhancement 3). ``offline_mode`` reflects the
    air-gapped degradation path (§1.1): local inference keeps working when the
    internet is down, so it does not disable the model.
    """
    started_at = datetime.now(UTC)
    clock = time.monotonic()
    conversation_id = body.conversation_id or str(uuid.uuid4())
    user_sub = current_user.get("sub", "")
    # A conversation id that belongs to someone else is indistinguishable from
    # one that does not exist (no existence leak) and is never read or written.
    if _conversation_is_foreign(request, user_sub, conversation_id):
        raise HTTPException(status_code=404, detail="conversation not found")
    offline_mode = bool(body.force_offline)
    reply: str | None = None
    tokens_used = 0
    # P7-T05 (§8.5): "research X" / "investigate X" / "look into X" defers to
    # the research agent. Keyword heuristic only, no LLM classifier in the
    # chat path; best-effort so a research failure never breaks the turn.
    from services.research.agent import detect_research_trigger

    research_question = detect_research_trigger(body.message)
    # P7-T06 (§8.6): decision-framing language ("should I", "help me decide",
    # "what are my options for") defers to decision support. Heuristic only.
    from services.decision_support.agent import detect_decision_trigger

    decision_question = detect_decision_trigger(body.message)
    if research_question:
        reply = _try_research(request, user_sub, research_question)
    elif decision_question:
        reply = _try_decision(request, user_sub, decision_question)
    elif _try_weekly_review_trigger(body.message):
        reply = _try_weekly_review(request, user_sub)
    else:
        # P7-T04 (§8.4): a deterministic trigger phrase defers to the reflection
        # agent. Best-effort: a reflection failure never breaks the chat turn.
        from services.analytics_service.reflection import detect_reflection_trigger

        if detect_reflection_trigger(body.message):
            reply = _try_reflection(request, user_sub)
    if not reply:
        reply, tokens_used = _answer_with_llm(request, user_sub, conversation_id, body.message)
    _persist_chat_turn(
        request,
        user_sub=user_sub,
        conversation_id=conversation_id,
        user_message=body.message,
        assistant_reply=reply,
        channel=body.channel,
        offline_mode=offline_mode,
        started_at=started_at,
    )
    return ChatResponse(
        reply=reply,
        conversation_id=conversation_id,
        tokens_used=tokens_used,
        latency_ms=int((time.monotonic() - clock) * 1000),
        offline_mode=offline_mode,
    )


def _conversation_is_foreign(request: Request, user_sub: str, conversation_id: str) -> bool:
    """True when ``conversation_id`` exists and is owned by a different user."""
    convo_table = Base.metadata.tables.get("conversation")
    try:
        convo_uuid = uuid.UUID(conversation_id)
        owner = uuid.UUID(user_sub)
    except ValueError:
        return False
    if convo_table is None:
        return False
    session = _get_session_factory(request)()
    try:
        row = session.execute(
            convo_table.select().where(convo_table.c.id == convo_uuid)
        ).fetchone()
        return row is not None and row.user_id != owner
    finally:
        session.close()


def _load_history(request: Request, user_sub: str, conversation_id: str) -> list[tuple[str, str]]:
    """Prior (role, content) turns of the caller's OWN conversation, oldest first."""
    convo_table = Base.metadata.tables.get("conversation")
    msg_table = Base.metadata.tables.get("conversation_message")
    try:
        convo_uuid = uuid.UUID(conversation_id)
        owner = uuid.UUID(user_sub)
    except ValueError:
        return []
    if convo_table is None or msg_table is None:
        return []
    session = _get_session_factory(request)()
    try:
        owned = session.execute(
            convo_table.select().where(
                convo_table.c.id == convo_uuid, convo_table.c.user_id == owner
            )
        ).fetchone()
        if owned is None:
            return []
        rows = session.execute(
            msg_table.select()
            .where(msg_table.c.conversation_id == convo_uuid)
            .order_by(msg_table.c.created_at, msg_table.c.id)
        ).fetchall()
        return [(r.role, r.content) for r in rows]
    except Exception:  # history is context, never a reason to fail the turn
        return []
    finally:
        session.close()


def _answer_with_llm(
    request: Request, user_sub: str, conversation_id: str, message: str
) -> tuple[str, int]:
    """Ask the local model; (reply, tokens). Degrades to an honest notice."""
    llm = getattr(request.app.state, "chat_llm", None)
    if llm is None:
        return _LLM_UNAVAILABLE, 0
    history = _load_history(request, user_sub, conversation_id)
    messages = build_messages(history, message, max_turns=history_turns_from_env())
    try:
        completion = llm.complete(messages)
    except ChatLLMError:
        return _LLM_UNAVAILABLE, 0
    return completion.text, completion.tokens


def _try_research(request: Request, user_sub: str, question: str) -> str | None:
    """Run the research agent for a chat prefix; None if it cannot run."""
    from services.research.agent import run_research

    try:
        factory = getattr(request.app.state, "db_session_factory", None)
        if factory is None or not user_sub:
            return None
        result = run_research(
            factory().get_bind(),
            user_id=user_sub,
            question=question,
            search_fn=getattr(request.app.state, "research_search_fn", None),
            llm_fn=getattr(request.app.state, "research_llm_fn", None),
        )
        memo = str(result.get("memo_md") or "")
        return memo or None
    except Exception:
        return None


def _try_weekly_review_trigger(message: str) -> bool:
    from services.weekly_review.agent import detect_weekly_review_trigger

    return detect_weekly_review_trigger(message) is not None


def _try_weekly_review(request: Request, user_sub: str) -> str | None:
    """Run the weekly review for a chat trigger; None if it cannot run."""
    from services.weekly_review.agent import run_weekly_review

    try:
        factory = getattr(request.app.state, "db_session_factory", None)
        if factory is None or not user_sub:
            return None
        result = run_weekly_review(factory().get_bind(), user_id=user_sub)
        content = str(result.get("content_md") or "")
        return content or None
    except Exception:
        return None


def _try_decision(request: Request, user_sub: str, question: str) -> str | None:
    """Run decision support for a chat trigger; None if it cannot run."""
    from services.decision_support.agent import run_decision_support

    try:
        factory = getattr(request.app.state, "db_session_factory", None)
        if factory is None or not user_sub:
            return None
        result = run_decision_support(
            factory().get_bind(),
            user_id=user_sub,
            question=question,
            llm_fn=getattr(request.app.state, "decision_llm_fn", None),
        )
        memo = str(result.get("memo_md") or "")
        return memo or None
    except Exception:
        return None


def _try_reflection(request: Request, user_sub: str) -> str | None:
    """Run the day reflection for a chat trigger; None if it cannot run."""
    from services.analytics_service.reflection import run_reflection

    try:
        factory = getattr(request.app.state, "db_session_factory", None)
        if factory is None or not user_sub:
            return None
        result = run_reflection(factory().get_bind(), user_id=user_sub, period="day")
        content = str(result.get("content_md") or "")
        return content or None
    except Exception:
        return None


def _persist_chat_turn(
    request: Request,
    *,
    user_sub: str,
    conversation_id: str,
    user_message: str,
    assistant_reply: str,
    channel: str,
    offline_mode: bool,
    started_at: datetime | None = None,
) -> None:
    """Persist one chat turn: conversation row + user/assistant messages.

    Best-effort (chat must never fail because memory write failed) but
    verifies cleanly in the E2E suite: P3-T07 sim 5 asserts message_count.
    """
    import uuid as _uuid

    from sqlalchemy import select, update

    convo_table = Base.metadata.tables.get("conversation")
    msg_table = Base.metadata.tables.get("conversation_message")
    user_table = Base.metadata.tables.get("user")
    if convo_table is None or msg_table is None:
        return
    try:
        convo_uuid = _uuid.UUID(conversation_id)
    except ValueError:
        return
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        now = datetime.now(UTC)
        # Explicit, strictly ordered timestamps: both rows are written in one
        # transaction (identical server-side now()), and history is replayed
        # to the model ordered by created_at.
        user_at = started_at or now
        reply_at = max(now, user_at + timedelta(microseconds=1))
        user_id: _uuid.UUID | None = None
        if user_table is not None and user_sub:
            # JWT sub is the user UUID (auth.py issues tokens with sub=user_id).
            user_row = session.execute(
                select(user_table.c.id).where(user_table.c.id == _uuid.UUID(user_sub))
            ).fetchone()
            if user_row is not None:
                user_id = user_row.id
        if user_id is None:
            return  # §2.9: conversation rows are user-owned; skip anonymous turns
        existing = session.execute(
            convo_table.select().where(convo_table.c.id == convo_uuid)
        ).fetchone()
        if existing is None:
            session.execute(
                convo_table.insert().values(
                    id=convo_uuid,
                    user_id=user_id,
                    title=user_message[:512] or None,
                    started_at=now,
                    last_message_at=now,
                    message_count=2,
                    summary_status="unsummarized",
                )
            )
        else:
            session.execute(
                update(convo_table)
                .where(convo_table.c.id == convo_uuid)
                .values(last_message_at=now, message_count=existing.message_count + 2)
            )
        session.execute(
            msg_table.insert().values(
                conversation_id=convo_uuid,
                role="user",
                content=user_message,
                channel=channel,
                created_at=user_at,
            )
        )
        session.execute(
            msg_table.insert().values(
                conversation_id=convo_uuid,
                role="assistant",
                content=assistant_reply,
                channel=channel,
                injected_context={"offline_mode": offline_mode},
                created_at=reply_at,
            )
        )
        session.commit()
    except Exception:  # memory persistence is best-effort
        session.rollback()


@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(
    request: Request,
    current_user: CurrentUser,
) -> list[ConversationSummary]:
    """List conversations for the current user (never another user's)."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("conversation")
        if table is None:
            return []
        owner = _user_uuid(current_user)
        if owner is None:
            return []
        rows = session.execute(
            table.select().where(table.c.user_id == owner).limit(50)
        ).fetchall()
        return [
            ConversationSummary(
                id=str(r.id),
                title=r.title,
                message_count=r.message_count,
                started_at=str(r.started_at) if r.started_at else None,
                last_message_at=str(r.last_message_at) if r.last_message_at else None,
            )
            for r in rows
        ]
    finally:
        session.close()


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(
    conversation_id: str,
    request: Request,
    current_user: CurrentUser,
) -> ConversationDetail:
    """Get one of the current user's conversations with its messages."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        convo_table = Base.metadata.tables.get("conversation")
        msg_table = Base.metadata.tables.get("conversation_message")
        if convo_table is None:
            raise HTTPException(status_code=404, detail="Not found")

        owner = _user_uuid(current_user)
        try:
            convo_uuid = uuid.UUID(conversation_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found"
            ) from exc
        row = session.execute(
            convo_table.select().where(convo_table.c.id == convo_uuid)
        ).fetchone()
        if not row or owner is None or row.user_id != owner:
            # 404 (not 403) so another user's conversation never leaks.
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

        messages: list[MessageResponse] = []
        if msg_table is not None:
            msg_rows = session.execute(
                msg_table.select()
                .where(msg_table.c.conversation_id == convo_uuid)
                .order_by(msg_table.c.created_at)
            ).fetchall()
            messages = [
                MessageResponse(
                    id=str(m.id),
                    role=m.role,
                    content=m.content,
                    channel=m.channel,
                    created_at=str(m.created_at) if m.created_at else None,
                )
                for m in msg_rows
            ]

        return ConversationDetail(
            id=str(row.id),
            title=row.title,
            message_count=row.message_count,
            started_at=str(row.started_at) if row.started_at else None,
            last_message_at=str(row.last_message_at) if row.last_message_at else None,
            messages=messages,
        )
    finally:
        session.close()
