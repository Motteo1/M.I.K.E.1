"""Schedule router (P6-T08 Phase A): unified timeline + conflict report.

- ``GET /api/v1/schedule/timeline`` - one poll for the UI: confirmed calendar
  events, scheduled activities, and due tasks merged and sorted by start.
- ``GET /api/v1/schedule/conflicts`` - fixed activities colliding with busy
  calendar windows, tier-classified via the pure resolver helpers.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from mike_common.db import Base
from services.calendar_service.schedule_manager import BusyWindow, overlaps

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from sqlalchemy.orm import Session

schedule_router = APIRouter(
    prefix="/api/v1/schedule",
    tags=["schedule"],
    dependencies=[Depends(get_current_user)],
)

_DEFAULT_WINDOW_DAYS = 7


def _session_factory(request: Request) -> Callable[[], Session] | None:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    return factory


def _user_id(current_user: CurrentUser) -> uuid.UUID:
    raw = current_user.get("sub", "")
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="Unknown principal") from exc


def _fetch_events(
    session: Session, user_id: uuid.UUID, window_start: datetime, window_end: datetime
) -> Sequence[Any]:
    table = Base.metadata.tables["calendar_event"]
    return session.execute(
        select(
            table.c.id,
            table.c.title,
            table.c.start_time,
            table.c.end_time,
            table.c.source,
            table.c.status,
        )
        .where(table.c.user_id == user_id)
        .where(table.c.status == "confirmed")
        .where(table.c.start_time < window_end)
        .where(table.c.end_time > window_start)
        .order_by(table.c.start_time)
    ).fetchall()


def _fetch_activities(
    session: Session, user_id: uuid.UUID, window_start: datetime, window_end: datetime
) -> Sequence[Any]:
    table = Base.metadata.tables["scheduled_activity"]
    return session.execute(
        select(
            table.c.id,
            table.c.title,
            table.c.desired_start,
            table.c.desired_end,
            table.c.scheduled_start,
            table.c.scheduled_end,
            table.c.flexibility,
            table.c.resolution_status,
            table.c.priority,
            table.c.linked_calendar_event_id,
        )
        .where(table.c.user_id == user_id)
        .where(table.c.resolution_status != "cancelled")
        .where(table.c.desired_start < window_end)
        .where(table.c.desired_end > window_start)
        .order_by(table.c.desired_start)
    ).fetchall()


def _activity_start(r: Any) -> datetime:
    result: datetime = r.scheduled_start if r.scheduled_start is not None else r.desired_start
    return result


def _activity_end(r: Any) -> datetime:
    result: datetime = r.scheduled_end if r.scheduled_end is not None else r.desired_end
    return result


def _tz_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


@schedule_router.get("/timeline")
def timeline(
    request: Request,
    current_user: CurrentUser,
    days: int = Query(default=_DEFAULT_WINDOW_DAYS, ge=1, le=31),
) -> dict[str, Any]:
    from fastapi import HTTPException

    factory = _session_factory(request)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    session = factory()
    try:
        uid = _user_id(current_user)
        now = datetime.now(UTC)
        window_end = now + timedelta(days=days)

        events = _fetch_events(session, uid, now, window_end)
        activities = _fetch_activities(session, uid, now, window_end)

        svc_items: list[dict[str, Any]] = []
        try:
            from services.task_service.db_repo import SqlAlchemyTaskRepository
            from services.task_service.service import TaskService

            svc = TaskService(repo=SqlAlchemyTaskRepository(session.get_bind()))  # type: ignore[arg-type]
            svc_items = [
                {
                    "kind": "task",
                    "id": f"task-{t.id}",
                    "title": t.title,
                    "start": t.due_date.isoformat() if t.due_date else now.isoformat(),
                    "priority": t.priority,
                    "status": t.status,
                }
                for t in svc.list_due(uid, now=now, within_days=days - 1)
            ]
        except Exception:
            svc_items = []

        items: list[dict[str, Any]] = []
        items.extend(
            {
                "kind": "event",
                "id": str(r.id),
                "title": r.title,
                "start": _tz_utc(r.start_time).isoformat(),
                "end": _tz_utc(r.end_time).isoformat(),
                "source": r.source,
            }
            for r in events
        )
        items.extend(
            {
                "kind": "activity",
                "id": str(r.id),
                "title": r.title,
                "start": _tz_utc(_activity_start(r)).isoformat(),
                "end": _tz_utc(_activity_end(r)).isoformat(),
                "flexibility": r.flexibility,
                "resolution_status": r.resolution_status,
                "priority": r.priority,
            }
            for r in activities
        )
        items.extend(svc_items)
        items.sort(key=lambda i: i["start"])
        return {"items": items}
    finally:
        session.close()


@schedule_router.get("/conflicts")
def conflicts(
    request: Request,
    current_user: CurrentUser,
    days: int = Query(default=_DEFAULT_WINDOW_DAYS, ge=1, le=31),
) -> dict[str, Any]:
    """Fixed activities colliding with busy calendar windows.

    Tier logic mirrors ``classify_sync_tier``: google-linked → 2, else 1.
    Severity: hard = fully inside a busy window; soft = partial overlap.
    """
    from fastapi import HTTPException

    factory = _session_factory(request)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    session = factory()
    try:
        uid = _user_id(current_user)
        now = datetime.now(UTC)
        window_end = now + timedelta(days=days)

        events = _fetch_events(session, uid, now, window_end)
        # Tier attribution follows the ACCOUNT provider (authoritative for
        # "synced to google"), not the event.source column.
        acct_table = Base.metadata.tables["calendar_account"]
        ev_table = Base.metadata.tables["calendar_event"]
        provider_rows = session.execute(
            select(ev_table.c.id, acct_table.c.provider)
            .join(acct_table, ev_table.c.account_id == acct_table.c.id)
            .where(ev_table.c.user_id == uid)
        ).fetchall()
        sources_by_id: dict[uuid.UUID, str] = {r.id: r.provider for r in provider_rows}
        busy = [
            BusyWindow(start=_tz_utc(r.start_time), end=_tz_utc(r.end_time))
            for r in events
        ]
        activities = _fetch_activities(session, uid, now, window_end)

        items: list[dict[str, Any]] = []
        for r in activities:
            if r.flexibility != "fixed":
                continue
            a_start = _tz_utc(_activity_start(r))
            a_end = _tz_utc(_activity_end(r))
            colliding = [w for w in busy if overlaps(a_start, a_end, w.start, w.end)]
            if not colliding:
                continue
            first = colliding[0]
            fully_inside = any(w.start <= a_start and a_end <= w.end for w in colliding)
            linked = r.linked_calendar_event_id
            linked_source = sources_by_id.get(linked) if linked is not None else None
            items.append(
                {
                    "id": str(r.id),
                    "title": r.title,
                    "desired_start": a_start.isoformat(),
                    "desired_end": a_end.isoformat(),
                    "busy_start": _tz_utc(first.start).isoformat(),
                    "busy_end": _tz_utc(first.end).isoformat(),
                    "severity": "hard" if fully_inside else "soft",
                    "tier_required": 2 if linked_source == "google" else 1,
                    "linked_event_id": str(linked) if linked is not None else None,
                }
            )
        items.sort(key=lambda i: i["desired_start"])
        return {"items": items}
    finally:
        session.close()


# ── Phase B: create + tier-gated reschedule ───────────────────────────────


def _linked_event_provider(session: Session, event_id: uuid.UUID) -> str | None:
    """Provider of the calendar account an event belongs to (or None)."""
    acct_table = Base.metadata.tables["calendar_account"]
    ev_table = Base.metadata.tables["calendar_event"]
    row = session.execute(
        select(acct_table.c.provider)
        .join(ev_table, ev_table.c.account_id == acct_table.c.id)
        .where(ev_table.c.id == event_id)
    ).fetchone()
    return row.provider if row else None


@schedule_router.post("/activities", status_code=201)
def create_activity(
    body: dict[str, Any],
    request: Request,
    current_user: CurrentUser,
) -> dict[str, Any]:
    """Create a scheduled activity (Tier 1: local, no approval needed)."""
    from datetime import datetime as dt_mod

    from pydantic import BaseModel as _BModel
    from pydantic import Field as _Field
    from pydantic import ValidationError as PydValidationError
    from pydantic import model_validator as _mv

    class _ActivityBody(_BModel):
        title: str = _Field(min_length=1, max_length=512)
        desired_start: dt_mod
        desired_end: dt_mod
        description: str | None = None
        flexibility: str = "flexible"
        priority: int = 2
        respect_quiet_hours: bool = False

        @_mv(mode="after")
        def _end_after_start(self) -> _ActivityBody:
            if self.desired_end < self.desired_start:
                raise ValueError("desired_end must not be before desired_start")
            return self

    uid = _user_id(current_user)
    try:
        parsed = _ActivityBody(**body)
    except PydValidationError as exc:
        from fastapi import HTTPException

        raise HTTPException(status_code=422, detail=str(exc.errors())) from exc

    factory = _session_factory(request)
    if factory is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    session = factory()
    activity_id = uuid.uuid4()
    try:
        table = Base.metadata.tables["scheduled_activity"]
        session.execute(
            table.insert().values(
                id=activity_id,
                user_id=uid,
                title=parsed.title,
                description=parsed.description,
                desired_start=parsed.desired_start,
                desired_end=parsed.desired_end,
                flexibility=parsed.flexibility,
                resolution_status="pending",
                priority=parsed.priority,
                respect_quiet_hours=parsed.respect_quiet_hours,
            )
        )
        session.commit()
    finally:
        session.close()
    return {
        "id": str(activity_id),
        "title": parsed.title,
        "desired_start": parsed.desired_start.isoformat(),
        "desired_end": parsed.desired_end.isoformat(),
        "flexibility": parsed.flexibility,
        "resolution_status": "pending",
        "priority": parsed.priority,
    }


@schedule_router.get("/activities")
def list_activities(
    request: Request,
    current_user: CurrentUser,
) -> dict[str, Any]:
    """List this user's scheduled activities (newest first)."""
    from fastapi import HTTPException

    factory = _session_factory(request)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    session = factory()
    try:
        uid = _user_id(current_user)
        table = Base.metadata.tables["scheduled_activity"]
        rows = session.execute(
            select(table)
            .where(table.c.user_id == uid)
            .order_by(table.c.created_at.desc())
            .limit(100)
        ).fetchall()
        return {
            "items": [
                {
                    "id": str(r.id),
                    "title": r.title,
                    "description": r.description,
                    "desired_start": _tz_utc(r.desired_start).isoformat(),
                    "desired_end": _tz_utc(r.desired_end).isoformat(),
                    "scheduled_start": (
                        _tz_utc(r.scheduled_start).isoformat() if r.scheduled_start else None
                    ),
                    "scheduled_end": (
                        _tz_utc(r.scheduled_end).isoformat() if r.scheduled_end else None
                    ),
                    "flexibility": r.flexibility,
                    "resolution_status": r.resolution_status,
                    "priority": r.priority,
                    "approval_id": str(r.approval_id) if r.approval_id else None,
                }
                for r in rows
            ]
        }
    finally:
        session.close()


class _RescheduleBody:
    """new_start required; new_end optional (defaults to same duration)."""


@schedule_router.post("/activities/{activity_id}/reschedule")
def reschedule_activity(
    activity_id: str,
    body: dict[str, Any],
    request: Request,
    current_user: CurrentUser,
) -> dict[str, Any]:
    """Propose a new window for an activity.

    Tier 1 (no linked google event): applies immediately, status=scheduled.
    Tier 2 (google-linked): creates an approval_request and marks the
        activity conflicted until approved.
    """
    from datetime import UTC as _UTC
    from datetime import datetime as _dt
    from datetime import timedelta as _td

    from fastapi import HTTPException
    from pydantic import BaseModel

    class RescheduleBody(BaseModel):
        new_start: _dt
        new_end: _dt | None = None

    try:
        parsed = RescheduleBody(**body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    factory = _session_factory(request)
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    session = factory()
    try:
        uid = _user_id(current_user)
        table = Base.metadata.tables["scheduled_activity"]
        row = session.execute(
            select(table).where(table.c.id == uuid.UUID(activity_id))
        ).fetchone()
        if row is None or row.user_id != uid:
            # 404 (not 403) so foreign rows never leak existence.
            raise HTTPException(status_code=404, detail="Activity not found")
        if row.scheduled_end:
            duration = _tz_utc(row.scheduled_end) - _tz_utc(row.scheduled_start)
        else:
            duration = _tz_utc(row.desired_end) - _tz_utc(row.desired_start)

        new_start = parsed.new_start
        new_end = parsed.new_end or (new_start + duration)

        tier_required = 1
        if row.linked_calendar_event_id is not None:
            provider = _linked_event_provider(session, row.linked_calendar_event_id)
            if provider == "google":
                tier_required = 2

        if tier_required <= 1:
            # Tier 1 local move: apply immediately.
            session.execute(
                table.update()
                .where(table.c.id == row.id)
                .values(
                    scheduled_start=new_start,
                    scheduled_end=new_end,
                    resolution_status="scheduled",
                )
            )
            session.commit()
            return {
                "id": activity_id,
                "applied": True,
                "tier_required": 1,
                "resolution_status": "scheduled",
                "scheduled_start": new_start.isoformat(),
                "scheduled_end": new_end.isoformat(),
            }

        # Tier 2: create approval_request + mark conflicted (§2.4 enum:
        # calendar_event_update is the closest action family for a synced
        # provider change; actor_service is the schedule manager).
        approval_table = Base.metadata.tables["approval_request"]
        approval_id = uuid.uuid4()
        now = _dt.now(_UTC)
        summary = f"Reschedule activity {row.title!r} to {new_start.isoformat()}"
        session.execute(
            approval_table.insert().values(
                id=approval_id,
                requester=uid,
                actor_service="calendar_service",
                action_type="calendar_event_update",
                summary=summary[:512],
                diff=(
                    "{\"activity_id\": \"" + str(row.id)
                    + "\", \"new_start\": \"" + new_start.isoformat()
                    + "\", \"new_end\": \"" + new_end.isoformat() + "\"}"
                ),
                risk_level="medium",
                risk_score=0.4,
                urgency_score=0.3,
                scope_score=0.3,
                tier=2,
                tier_reasoning="provider-synced event: standard approval required",
                context_profile="default_generic",
                expires_at=now + _td(hours=48),
                mfa_required=False,
                status="pending",
            )
        )
        session.execute(
            table.update()
            .where(table.c.id == row.id)
            .values(
                resolution_status="conflicted",
                approval_id=approval_id,
            )
        )
        session.commit()
        return {
            "id": activity_id,
            "applied": False,
            "tier_required": 2,
            "approval_id": str(approval_id),
            "resolution_status": "conflicted",
        }
    finally:
        session.close()


__all__ = ["schedule_router"]
