"""Task domain record, dict-backed repository, and the TaskService (§2.11).

The service layer is persistence-agnostic: ``TaskRepository`` is the seam a
SQLAlchemy implementation plugs into (matching the ``task`` table shape),
while tests use the in-memory store.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, time, timedelta
from typing import Any

__all__ = [
    "CycleError",
    "NotFoundError",
    "Task",
    "TaskFilter",
    "TaskPage",
    "TaskRepository",
    "TaskService",
    "TaskValidationError",
]

VALID_STATUSES = frozenset({"backlog", "todo", "in_progress", "blocked", "done", "cancelled"})
VALID_SOURCES = frozenset({"manual", "llm", "calendar", "event"})
VALID_PRIORITIES = frozenset({1, 2, 3, 4})

# Open/closed partition shared by the Item 4 views (mirrors digest.py).
_CLOSED_STATUSES = frozenset({"done", "cancelled"})

#: Query alias accepted by ``list_tasks_for_user``: every status that is not
#: closed. Not a stored status; it exists so callers (the n8n digest and
#: planner trigger) share ONE definition of "open".
OPEN_ALIAS = "open"
_MAX_PAGE_SIZE = 100
# §2.11 priority is 1=Low … 4=Critical, so "higher priority first" sorts
# by descending numeric value (the UI badges agree: 4→high).
# due_date is never None inside the filtered views, but the paged sort uses
# the _EPOCH sentinel only for type-safety of the tuple compare.
_DAY_START = time.min
_DAY_END = time(23, 59, 59, 999999)
_EPOCH = datetime(1, 1, 1, tzinfo=UTC)


class TaskValidationError(ValueError):
    """A task payload violates §2.11 constraints."""


class NotFoundError(LookupError):
    """The referenced task does not exist (or belongs to another user)."""


class CycleError(TaskValidationError):
    """Setting a parent would create a subtask cycle."""


@dataclass(slots=True)
class Task:
    """In-memory mirror of the §2.11 ``task`` table."""

    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    description: str | None = None
    project: str | None = None
    tags: list[str] = field(default_factory=list)
    priority: int = 2
    status: str = "todo"
    due_date: datetime | None = None
    reminder_at: datetime | None = None
    source: str = "manual"
    linked_knowledge_ids: list[uuid.UUID] = field(default_factory=list)
    linked_calendar_event_id: uuid.UUID | None = None
    approval_id: uuid.UUID | None = None
    parent_task_id: uuid.UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class TaskFilter:
    """Query mirrors INDEX(user_id, status, due_date) access paths."""

    user_id: uuid.UUID
    status: str | None = None
    project: str | None = None
    tag: str | None = None
    due_before: datetime | None = None
    due_after: datetime | None = None
    parent_task_id: uuid.UUID | None = None
    include_children: bool = False


class TaskRepository:
    """Dict-backed store; swap for SQLAlchemy in production wiring."""

    def __init__(self) -> None:
        self._tasks: dict[uuid.UUID, Task] = {}

    def add(self, task: Task) -> Task:
        self._tasks[task.id] = task
        return task

    def get(self, task_id: uuid.UUID) -> Task | None:
        return self._tasks.get(task_id)

    def delete(self, task_id: uuid.UUID) -> bool:
        return self._tasks.pop(task_id, None) is not None

    def all(self) -> list[Task]:
        return list(self._tasks.values())


@dataclass(frozen=True, slots=True)
class TaskPage:
    """One deterministic page over :class:`TaskFilter` (Item 4)."""

    items: list[Task]
    total: int
    page: int
    page_size: int

    @property
    def has_next(self) -> bool:
        return self.page * self.page_size < self.total


class TaskService:
    """CRUD + subtask graph + filters over a :class:`TaskRepository`."""

    def __init__(self, repo: TaskRepository | None = None) -> None:
        self._repo = repo if repo is not None else TaskRepository()

    # ── create / read ────────────────────────────────────────────────

    def create(
        self,
        *,
        user_id: uuid.UUID,
        title: str,
        description: str | None = None,
        project: str | None = None,
        tags: list[str] | None = None,
        priority: int = 2,
        status: str = "todo",
        due_date: datetime | None = None,
        reminder_at: datetime | None = None,
        source: str = "manual",
        linked_knowledge_ids: list[uuid.UUID] | None = None,
        linked_calendar_event_id: uuid.UUID | None = None,
        parent_task_id: uuid.UUID | None = None,
    ) -> Task:
        title = (title or "").strip()
        if not title:
            raise TaskValidationError("title is required")
        if len(title) > 512:
            raise TaskValidationError("title must be <= 512 characters (§2.11)")
        if priority not in VALID_PRIORITIES:
            raise TaskValidationError("priority must be 1..4")
        if status not in VALID_STATUSES:
            raise TaskValidationError(f"status must be one of {sorted(VALID_STATUSES)}")
        if source not in VALID_SOURCES:
            raise TaskValidationError(f"source must be one of {sorted(VALID_SOURCES)}")

        if parent_task_id is not None:
            parent = self._repo.get(parent_task_id)
            if parent is None or parent.user_id != user_id:
                raise NotFoundError("parent task not found")

        task = Task(
            id=uuid.uuid4(),
            user_id=user_id,
            title=title,
            description=description,
            project=project,
            tags=list(tags or []),
            priority=priority,
            status=status,
            due_date=due_date,
            reminder_at=reminder_at,
            source=source,
            linked_knowledge_ids=list(linked_knowledge_ids or []),
            linked_calendar_event_id=linked_calendar_event_id,
            parent_task_id=parent_task_id,
        )
        return self._repo.add(task)

    def get(self, task_id: uuid.UUID) -> Task:
        task = self._repo.get(task_id)
        if task is None:
            raise NotFoundError(f"task {task_id} not found")
        return task

    # ── update / delete ──────────────────────────────────────────────

    def update(self, task_id: uuid.UUID, **changes: Any) -> Task:
        task = self.get(task_id)
        allowed = {
            "title",
            "description",
            "project",
            "tags",
            "priority",
            "status",
            "due_date",
            "reminder_at",
            "source",
            "linked_knowledge_ids",
            "linked_calendar_event_id",
            "parent_task_id",
        }
        unknown = set(changes) - allowed
        if unknown:
            raise TaskValidationError(f"unknown fields: {sorted(unknown)}")

        if "title" in changes:
            new_title = (changes["title"] or "").strip()
            if not new_title or len(new_title) > 512:
                raise TaskValidationError("title must be non-empty and <= 512 chars")
            changes["title"] = new_title
        if "priority" in changes and changes["priority"] not in VALID_PRIORITIES:
            raise TaskValidationError("priority must be 1..4")
        if "status" in changes and changes["status"] not in VALID_STATUSES:
            raise TaskValidationError(f"status must be one of {sorted(VALID_STATUSES)}")
        if "source" in changes and changes["source"] not in VALID_SOURCES:
            raise TaskValidationError(f"source must be one of {sorted(VALID_SOURCES)}")

        new_parent = changes.get("parent_task_id", ...)
        if new_parent is not ... and new_parent is not None:
            if new_parent == task.id:
                raise CycleError("a task cannot be its own parent")
            # Walk ancestors from the proposed parent; if we reach this task
            # first the change would create a cycle.
            cursor = self._repo.get(new_parent)
            while cursor is not None:
                if cursor.id == task.id:
                    raise CycleError("parent change would create a cycle")
                cursor = (
                    self._repo.get(cursor.parent_task_id)
                    if cursor.parent_task_id is not None
                    else None
                )

        updated = replace(task, **changes, updated_at=datetime.now(UTC))
        return self._repo.add(updated)

    def delete(self, task_id: uuid.UUID) -> None:
        self.get(task_id)  # NotFound if missing
        # Cascade: remove any children of this task.
        children = [t for t in self._repo.all() if t.parent_task_id == task_id]
        for child in children:
            self.delete(child.id)
        self._repo.delete(task_id)

    # ── ownership-scoped mutations (Item 2b, defense-in-depth) ───────
    #
    # The API gateway already scopes by JWT sub (P3-T11 D2); these variants
    # make ownership a SERVICE-level invariant so any non-API writer
    # (scripts, n8n, future transports) cannot bypass it.

    def _require_owner(self, user_id: uuid.UUID, task_id: uuid.UUID) -> Task:
        task = self.get(task_id)
        if task.user_id != user_id:
            # NotFound (not Forbidden) so foreign task existence never leaks.
            raise NotFoundError(f"task {task_id} not found")
        return task

    def update_scoped(
        self, user_id: uuid.UUID, task_id: uuid.UUID, **changes: Any
    ) -> Task:
        """update() but refuses to touch another user's task."""
        self._require_owner(user_id, task_id)
        return self.update(task_id, **changes)

    def complete_scoped(
        self, user_id: uuid.UUID, task_id: uuid.UUID, *, at: datetime | None = None
    ) -> Task:
        """complete() but refuses to complete another user's task."""
        self._require_owner(user_id, task_id)
        return self.complete(task_id, at=at)

    def delete_scoped(self, user_id: uuid.UUID, task_id: uuid.UUID) -> None:
        """delete() with ownership check + ownership-preserving cascade."""
        self._require_owner(user_id, task_id)
        children = [
            t
            for t in self._repo.all()
            if t.parent_task_id == task_id and t.user_id == user_id
        ]
        for child in children:
            self.delete_scoped(user_id, child.id)
        self._repo.delete(task_id)

    # ── status transitions ───────────────────────────────────────────

    def complete(self, task_id: uuid.UUID, *, at: datetime | None = None) -> Task:
        task = self.get(task_id)
        if task.status == "cancelled":
            raise TaskValidationError("cannot complete a cancelled task")
        when = at or datetime.now(UTC)
        if task.status == "done":
            return task
        return self._mark_done(task, when)

    def _mark_done(self, task: Task, when: datetime) -> Task:
        done = replace(task, status="done", completed_at=when, updated_at=datetime.now(UTC))
        return self._repo.add(done)

    # ── queries ──────────────────────────────────────────────────────

    def list_tasks(self, flt: TaskFilter) -> list[Task]:
        out: list[Task] = []
        for task in self._repo.all():
            if task.user_id != flt.user_id:
                continue
            if not flt.include_children and task.parent_task_id is not None:
                continue
            if flt.status is not None and task.status != flt.status:
                continue
            if flt.project is not None and task.project != flt.project:
                continue
            if flt.tag is not None and flt.tag not in task.tags:
                continue
            if flt.due_before is not None and (task.due_date is None or task.due_date > flt.due_before):
                continue
            if flt.due_after is not None and (task.due_date is None or task.due_date < flt.due_after):
                continue
            out.append(task)
        return out

    def list_tasks_for_user(
        self, user_id: uuid.UUID, status: str | None = None
    ) -> list[Task]:
        """The caller's tasks, optionally filtered by ``status``.

        ``status`` is a stored status or the ``open`` alias (not done or
        cancelled). Anything else raises ``TaskValidationError``.
        """
        if status is not None and status != OPEN_ALIAS and status not in VALID_STATUSES:
            raise TaskValidationError(
                f"status must be one of {sorted(VALID_STATUSES | {OPEN_ALIAS})}"
            )
        tasks = [t for t in self._repo.all() if t.user_id == user_id]
        if status is None:
            return tasks
        if status == OPEN_ALIAS:
            return [t for t in tasks if t.status not in _CLOSED_STATUSES]
        return [t for t in tasks if t.status == status]

    def list_subtasks(self, parent_id: uuid.UUID) -> list[Task]:
        return [t for t in self._repo.all() if t.parent_task_id == parent_id]

    # ── due/overdue views + pagination (Item 4) ──────────────────────
    #
    # Day-window and open-status semantics deliberately mirror
    # digest.py (P2-T13) so the service and the n8n digest share ONE
    # definition of "due" and can never disagree.

    @staticmethod
    def _start_of_day(day: datetime) -> datetime:
        return datetime.combine(
            day.date(), _DAY_START, tzinfo=day.tzinfo or UTC
        )

    @staticmethod
    def _end_of_day(day: datetime) -> datetime:
        return datetime.combine(
            day.date(), _DAY_END, tzinfo=day.tzinfo or UTC
        )

    def list_due(
        self, user_id: uuid.UUID, *, now: datetime, within_days: int = 0
    ) -> list[Task]:
        """Open tasks due in [start_of_day(now), end_of_day(now + within_days)].

        Sorted by due_date then priority. Subtasks are always excluded —
        roll child tasks up at the call site if a view needs them.
        """
        start = self._start_of_day(now)
        end = self._end_of_day(now + timedelta(days=within_days))
        out = [
            t
            for t in self._repo.all()
            if t.user_id == user_id
            and t.parent_task_id is None
            and t.status not in _CLOSED_STATUSES
            and t.due_date is not None
            and start <= t.due_date <= end
        ]
        return sorted(out, key=lambda t: (t.due_date, -t.priority))

    def list_overdue(self, user_id: uuid.UUID, *, now: datetime) -> list[Task]:
        """Open tasks whose due_date is before start_of_day(now), oldest first."""
        start = self._start_of_day(now)
        out = [
            t
            for t in self._repo.all()
            if t.user_id == user_id
            and t.parent_task_id is None
            and t.status not in _CLOSED_STATUSES
            and t.due_date is not None
            and t.due_date < start
        ]
        return sorted(out, key=lambda t: t.due_date or _EPOCH)

    def list_tasks_paged(self, flt: TaskFilter, *, page: int, page_size: int) -> TaskPage:
        """Deterministic page over :class:`TaskFilter` (no dup/gap across pages).

        Ordering: due_date (None last), then priority, then created_at,
        then id — stable under pagination because it is a total order.
        """
        if page < 1:
            raise TaskValidationError("page must be >= 1")
        if page_size < 1 or page_size > _MAX_PAGE_SIZE:
            raise TaskValidationError(f"page_size must be 1..{_MAX_PAGE_SIZE}")

        matching = self.list_tasks(flt)
        matching.sort(
            key=lambda t: (
                t.due_date is None,
                t.due_date or _EPOCH,
                -t.priority,
                t.created_at,
                t.id,
            )
        )
        start = (page - 1) * page_size
        return TaskPage(
            items=matching[start : start + page_size],
            total=len(matching),
            page=page,
            page_size=page_size,
        )

    def add_knowledge_link(self, task_id: uuid.UUID, kb_id: uuid.UUID) -> Task:
        task = self.get(task_id)
        if kb_id not in task.linked_knowledge_ids:
            return self.update(task_id, linked_knowledge_ids=[*task.linked_knowledge_ids, kb_id])
        return task
