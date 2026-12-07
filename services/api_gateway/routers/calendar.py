"""§3.8 read-only surface: calendar events in a window.

``GET /api/v1/calendar/events?from=now&to=+24h`` is what the reminders
workflow sweeps. It returns events overlapping ``[from, to)`` for the current
principal; creating, moving or deleting events stays with the calendar service
and the approval engine.
"""

from __future__ import annotations

import uuid
from datetime import datetime  # noqa: TC003 - pydantic resolves this annotation
from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user
from .windows import parse_point

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1/calendar",
    tags=["digests"],
    dependencies=[Depends(get_current_user)],
)


class CalendarEventOut(BaseModel):
    id: uuid.UUID
    title: str
    description: str | None = None
    location: str | None = None
    start_time: datetime
    end_time: datetime
    is_all_day: bool = False
    attendees: list[dict[str, object]] = []
    status: str
    source: str


class CalendarEventList(BaseModel):
    items: list[CalendarEventOut]
    count: int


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


@router.get("/events", response_model=CalendarEventList)
def list_events(
    request: Request,
    user: CurrentUser,
    from_: str = Query("now", alias="from"),
    to: str = Query("+24h"),
    limit: int = Query(200, ge=1, le=500),
) -> CalendarEventList:
    """Events overlapping the window, earliest start first."""
    from mike_common.db import Base

    try:
        start = parse_point(from_)
        end = parse_point(to)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if end <= start:
        raise HTTPException(status_code=422, detail="'to' must be after 'from'")

    table = Base.metadata.tables["calendar_event"]
    session = _session(request)
    try:
        rows = session.execute(
            table.select()
            .where(table.c.user_id == _user_id(user))
            .where(table.c.start_time < end)
            .where(table.c.end_time > start)
            .order_by(table.c.start_time)
            .limit(limit)
        ).fetchall()
    finally:
        session.close()

    items = [
        CalendarEventOut(
            id=row.id,
            title=row.title,
            description=row.description,
            location=row.location,
            start_time=row.start_time,
            end_time=row.end_time,
            is_all_day=bool(row.is_all_day),
            attendees=list(row.attendees or []),
            status=row.status,
            source=row.source,
        )
        for row in rows
    ]
    return CalendarEventList(items=items, count=len(items))


__all__ = ["CalendarEventList", "CalendarEventOut", "router"]
