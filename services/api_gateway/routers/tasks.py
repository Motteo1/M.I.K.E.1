"""Tasks + reminders routers (P6-T02 / P6-T03).

- ``POST /api/v1/tasks`` / ``GET /api/v1/tasks`` / ``GET /api/v1/tasks/due``:
  the TaskService domain (create, ownership-scoped views) finally has a
  gateway surface.
- ``POST /api/v1/tasks/{id}/complete``: marks a task done — 404 for unknown
  or foreign tasks (ownership scope), 409 when already done.
- ``GET /api/v1/reminders/due``: what the signed-in user should see right now
  (calendar-event leads + task due-today) for UI pop-ups.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from services.task_service.db_repo import SqlAlchemyTaskRepository
from services.task_service.service import (
    NotFoundError,
    TaskService,
    TaskValidationError,
)

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session


tasks_router = APIRouter(
    prefix="/api/v1/tasks",
    tags=["tasks"],
    dependencies=[Depends(get_current_user)],
)
reminders_router = APIRouter(
    prefix="/api/v1/reminders",
    tags=["reminders"],
    dependencies=[Depends(get_current_user)],
)


# ── helpers ──────────────────────────────────────────────────────────────────


def _session(request: Request) -> Session:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory()


def _service(request: Request) -> tuple[TaskService, Session]:
    session = _session(request)
    repo = SqlAlchemyTaskRepository(session.get_bind())  # type: ignore[arg-type]
    return TaskService(repo=repo), session  # type: ignore[arg-type]


def _user_id(current_user: CurrentUser) -> uuid.UUID:
    raw = current_user.get("sub", "")
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Unknown principal") from exc


def _task_out(task: Any) -> dict[str, Any]:
    return {
        "id": str(task.id),
        "user_id": str(task.user_id),
        "title": task.title,
        "description": task.description,
        "priority": task.priority,
        "status": task.status,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "parent_task_id": str(task.parent_task_id) if task.parent_task_id else None,
    }


# ── tasks (P6-T03) ───────────────────────────────────────────────────────────


class TaskCreateBody(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    description: str | None = None
    priority: int = 2
    due_date: datetime | None = None
    reminder_at: datetime | None = None
    tags: list[str] = []


@tasks_router.post("", status_code=201)
def create_task(
    body: TaskCreateBody,
    request: Request,
    current_user: CurrentUser,
) -> dict[str, Any]:
    svc, _session = _service(request)
    try:
        task = svc.create(
            user_id=_user_id(current_user),
            title=body.title,
            description=body.description,
            priority=body.priority,
            due_date=body.due_date,
            reminder_at=body.reminder_at,
            tags=body.tags,
        )
    except TaskValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _task_out(task)


@tasks_router.get("")
def list_tasks(
    request: Request, current_user: CurrentUser, status: str | None = None
) -> dict[str, Any]:
    """List the caller's tasks; ``status`` is a stored status or ``open``."""
    svc, _session = _service(request)
    try:
        tasks = svc.list_tasks_for_user(_user_id(current_user), status=status)
    except TaskValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"items": [_task_out(t) for t in tasks]}


@tasks_router.get("/due")
def due_tasks(
    request: Request,
    current_user: CurrentUser,
    within_days: int = 0,
) -> dict[str, Any]:
    svc, _session = _service(request)
    tasks = svc.list_due(
        _user_id(current_user), now=datetime.now(UTC), within_days=max(0, within_days)
    )
    return {"items": [_task_out(t) for t in tasks]}


@tasks_router.post("/{task_id}/complete")
def complete_task(
    task_id: str,
    request: Request,
    current_user: CurrentUser,
) -> dict[str, Any]:
    svc, _session = _service(request)
    uid = _user_id(current_user)
    try:
        task = svc.get(uuid.UUID(task_id))
    except (NotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    if task.user_id != uid:
        # Ownership scope: foreign tasks are indistinguishable from missing.
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status == "done":
        raise HTTPException(status_code=409, detail="Task already done")
    if task.status == "cancelled":
        raise HTTPException(status_code=400, detail="Cannot complete a cancelled task")
    try:
        done = svc.complete_scoped(uid, uuid.UUID(task_id))
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail="Task not found") from exc
    return _task_out(done)


# ── reminders (P6-T02) ───────────────────────────────────────────────────────


@reminders_router.get("/due")
def due_reminders(
    request: Request,
    current_user: CurrentUser,
    window_minutes: int = 60,
) -> dict[str, Any]:
    from sqlalchemy import select

    from mike_common.db import Base
    from services.calendar_service.reminders import compute_reminder_times

    session = _session(request)
    uid = _user_id(current_user)
    now = datetime.now(UTC)
    table = Base.metadata.tables["calendar_event"]
    rows = session.execute(
        select(table.c.id, table.c.title, table.c.start_time, table.c.reminder_minutes)
        .where(table.c.user_id == uid)
        .where(table.c.status == "confirmed")
        .where(table.c.start_time > now)
    ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        start = r.start_time if r.start_time.tzinfo else r.start_time.replace(tzinfo=UTC)
        if start <= now:
            continue
        for fire_at in compute_reminder_times(start, list(r.reminder_minutes or [])):
            if fire_at <= now:
                minutes = int((start - fire_at).total_seconds() // 60)
                items.append(
                    {
                        "kind": "calendar",
                        "id": f"{r.id}:{minutes}",
                        "event_id": str(r.id),
                        "title": r.title,
                        "minutes_before": minutes,
                        "fire_at": fire_at.isoformat(),
                        "start_at": start.isoformat(),
                    }
                )
    # Tasks due today ride the same surface so one poll drives the UI.
    svc, session2 = _service(request)
    for t in svc.list_due(uid, now=now, within_days=0):
        items.append(
            {
                "kind": "task",
                "id": f"task-{t.id}",
                "task_id": str(t.id),
                "title": t.title,
                "due_date": t.due_date.isoformat() if t.due_date else None,
            }
        )
        session2.rollback()
    return {"items": items}


__all__ = ["reminders_router", "tasks_router"]
