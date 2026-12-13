"""``POST /api/v1/notifications`` — the delivery path for n8n workflows.

Digests, reminders, alerts and status pings used to be POSTed to
``/api/v1/chat`` (wrong body field, and chat means "talk to the LLM"). This
endpoint queues a Telegram outbox row for the caller — the instance owner for
the automation channel (§4.3) — and the telegram worker flushes it
(``telegram_bot.reminders_outbox``, durable and offline-deferring per §4.9).

- Rows are ``telegram:<chat_id>`` when the account is linked, else
  ``telegram-user:<user_id>``: still stored, and delivered once linked.
- The message text is never copied into ``audit_log`` (§4.7 records that a
  notification was queued, its kind and length, not its content).
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from mike_common.db.models import AuditLog, OutboxMessage, User

from ..dependencies import CurrentUser, get_current_user, get_db

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

MAX_CONTENT_CHARS = 4000
_KIND_LABEL = {"info": "Info", "digest": "Digest", "reminder": "Reminder", "alert": "Alert"}

notifications_router = APIRouter(
    prefix="/api/v1/notifications",
    tags=["notifications"],
    dependencies=[Depends(get_current_user)],
)


class NotificationRequest(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_CONTENT_CHARS)
    title: str | None = Field(default=None, max_length=200)
    kind: Literal["info", "digest", "reminder", "alert"] = "info"

    @field_validator("content", mode="before")
    @classmethod
    def _coerce_content(cls, value: Any) -> Any:
        """Workflow expressions may yield a list or object (e.g. a reminders
        array); notifications are plain text, so flatten rather than 422."""
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            value = "\n".join(value)
        elif value is not None and not isinstance(value, str):
            value = json.dumps(value, default=str, ensure_ascii=False)
        if isinstance(value, str):
            # PostgreSQL text columns reject NUL; strip it, then trim.
            value = value.replace("\u0000", "").strip()
        return value


class NotificationResponse(BaseModel):
    id: uuid.UUID
    status: Literal["queued"] = "queued"
    delivery: Literal["telegram", "unlinked"]


@notifications_router.post("", status_code=201, response_model=NotificationResponse)
def queue_notification(
    body: NotificationRequest,
    current_user: CurrentUser,
    session: Session = Depends(get_db),
) -> NotificationResponse:
    user_id = uuid.UUID(current_user["sub"])
    chat_id = session.execute(
        select(User.telegram_chat_id).where(User.id == user_id)
    ).scalar_one_or_none()
    linked = chat_id is not None
    recipient = f"telegram:{chat_id}" if linked else f"telegram-user:{user_id}"
    subject = f"[{_KIND_LABEL[body.kind]}] {body.title or 'Notification'}"[:512]
    message_id = uuid.uuid4()
    session.add(
        OutboxMessage(
            id=message_id,
            user_id=user_id,
            recipient=recipient,
            subject=subject,
            body=body.content,
            attachments=[],
        )
    )
    session.add(
        AuditLog(
            actor=str(current_user.get("sub", ""))[:64],
            actor_type="service" if current_user.get("token_id") == "automation" else "user",
            action="notification.queued",
            target=f"outbox:{message_id}",
            metadata_json={
                "kind": body.kind,
                "delivery": "telegram" if linked else "unlinked",
                "chars": len(body.content),
            },
            result="success",
        )
    )
    session.commit()
    return NotificationResponse(id=message_id, delivery="telegram" if linked else "unlinked")
