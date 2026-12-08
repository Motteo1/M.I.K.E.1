"""§3.4 conversation summarization surface.

``POST /api/v1/conversations/{id}/summarize`` is what the 6-hour summarizer
workflow calls. The gateway derives a deterministic offline digest from the
stored messages and marks the conversation summarized; it never invents
content or calls an external model. Saving the digest as knowledge stays with
``conversation_summary_save`` (Tier 1 approval) — this endpoint does not write
knowledge items.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1",
    tags=["conversations"],
    dependencies=[Depends(get_current_user)],
)

_MAX_MESSAGES = 40
_MAX_MESSAGE_CHARS = 300
_MAX_SUMMARY_CHARS = 4000


class SummarizeRequest(BaseModel):
    save_as_auto_discovered: bool = True


class SummarizeResponse(BaseModel):
    conversation_id: uuid.UUID
    title: str | None = None
    message_count: int
    summary: str
    summary_status: str


def _session(request: Request) -> Session:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory()


def _user_id(user: CurrentUser) -> uuid.UUID:
    try:
        return uuid.UUID(user.get("sub", ""))
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Unknown principal") from exc


def _clip(text: str, limit: int = _MAX_MESSAGE_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _summarize(title: str | None, messages: list[Any]) -> str:
    if not messages:
        return f"{title or 'Conversation'}: no messages yet."
    lines = [f"{m.role}: {_clip(str(m.content))}" for m in messages[-_MAX_MESSAGES:]]
    header = f"{title or 'Conversation'} — {len(messages)} message(s):"
    return "\n".join([header, *lines])[:_MAX_SUMMARY_CHARS]


@router.post("/conversations/{conversation_id}/summarize", response_model=SummarizeResponse)
def summarize_conversation(
    conversation_id: str,
    body: SummarizeRequest,
    request: Request,
    user: CurrentUser,
) -> SummarizeResponse:
    """Summarize one owned conversation (idempotent, offline)."""
    from mike_common.db import Base

    try:
        convo_id = uuid.UUID(conversation_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc

    convo_table = Base.metadata.tables["conversation"]
    msg_table = Base.metadata.tables["conversation_message"]
    session = _session(request)
    try:
        row = session.execute(
            convo_table.select().where(
                convo_table.c.id == convo_id,
                convo_table.c.user_id == _user_id(user),
            )
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        messages = session.execute(
            msg_table.select()
            .where(msg_table.c.conversation_id == convo_id)
            .order_by(msg_table.c.created_at)
        ).fetchall()
        summary = _summarize(row.title, list(messages))
        status = "summarized"
        session.execute(
            convo_table.update()
            .where(convo_table.c.id == convo_id)
            .values(summary_status=status)
        )
        session.commit()
    finally:
        session.close()

    return SummarizeResponse(
        conversation_id=convo_id,
        title=row.title,
        message_count=len(messages),
        summary=summary,
        summary_status=status,
    )


__all__ = ["SummarizeRequest", "SummarizeResponse", "router"]
