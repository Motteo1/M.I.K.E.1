"""Chat router: POST /api/v1/chat, conversation list and detail."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

from mike_common.db import Base

from ..dependencies import get_current_user

router = APIRouter(
    prefix="/api/v1",
    tags=["chat"],
    dependencies=[Depends(get_current_user)],
)


# ── Request/Response Models ─────────────────────────────────────────────────


class ChatRequest(BaseModel):
    message: str
    conversation_id: str | None = None


class ChatResponse(BaseModel):
    reply: str
    conversation_id: str
    tokens_used: int | None = None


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


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.post("/chat", response_model=ChatResponse)
def send_chat(body: ChatRequest, request: Request) -> ChatResponse:
    """Send a chat message — routes through n8n webhook (stubbed for now)."""
    conversation_id = body.conversation_id or str(uuid.uuid4())
    # In production, this forwards to n8n webhook and returns the LLM response.
    # For now, return a stubbed response.
    return ChatResponse(
        reply=f"[Stubbed response to: {body.message}]",
        conversation_id=conversation_id,
        tokens_used=0,
    )


@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(request: Request) -> list[ConversationSummary]:
    """List conversations for the current user."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        table = Base.metadata.tables.get("conversation")
        if table is None:
            return []
        rows = session.execute(table.select().limit(50)).fetchall()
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
def get_conversation(conversation_id: str, request: Request) -> ConversationDetail:
    """Get a conversation with its messages."""
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        convo_table = Base.metadata.tables.get("conversation")
        msg_table = Base.metadata.tables.get("conversation_message")
        if convo_table is None:
            raise HTTPException(status_code=404, detail="Not found")

        row = session.execute(
            convo_table.select().where(convo_table.c.id == uuid.UUID(conversation_id))
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

        messages: list[MessageResponse] = []
        if msg_table is not None:
            msg_rows = session.execute(
                msg_table.select()
                .where(msg_table.c.conversation_id == uuid.UUID(conversation_id))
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
