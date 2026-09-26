"""SQLAlchemy-backed ``TaskRepository`` (Item 2a — task persistence).

Implements the exact seam ``TaskService`` already programs against
(``add``/``get``/``delete``/``all``) over the §2.11 ``task`` table via the
shared ``Base`` metadata. Production wiring passes a real engine; the
dict-backed repository remains for unit tests.

Row mapping is deliberately explicit (no ORM identity-map leakage): every
``get``/``all`` returns a fresh ``services.task_service.service.Task``
dataclass, so callers can mutate/``replace`` freely and write back via
``add`` — same semantics as the dict-backed store, now durable.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import IntegrityError

from mike_common.db import Base

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.engine import Engine

from services.task_service.service import Task

__all__ = ["SqlAlchemyTaskRepository"]

_TABLE = "task"


class SqlAlchemyTaskRepository:
    """Durable ``TaskRepository`` over the ``task`` table."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _table(self) -> Any:
        return Base.metadata.tables[_TABLE]

    def add(self, task: Task) -> Task:
        table = self._table()
        values = {
            "id": task.id,
            "user_id": task.user_id,
            "parent_task_id": task.parent_task_id,
            "title": task.title,
            "description": task.description,
            "project": task.project,
            "tags": list(task.tags),
            "priority": task.priority,
            "status": task.status,
            "due_date": task.due_date,
            "reminder_at": task.reminder_at,
            "source": task.source,
            "linked_knowledge_ids": list(task.linked_knowledge_ids),
            "linked_calendar_event_id": task.linked_calendar_event_id,
            "approval_id": task.approval_id,
            "completed_at": task.completed_at,
        }
        with self._engine.begin() as conn:
            self._upsert(conn, table, values, task.id)
        return task

    def _upsert(
        self, conn: Any, table: Any, values: dict[str, Any], task_id: Any
    ) -> None:
        """Dialect-aware upsert (dict-repo ``add`` overwrites on re-add).

        The Core ``table.insert()`` construct has no ``on_conflict_*`` — those
        methods exist only on the dialect-specific insert, so the previous
        ``hasattr`` probe was always False and a re-``add()`` re-issued a
        plain INSERT against the UNIQUE primary key. PostgreSQL (production)
        and SQLite (harness) both support ``ON CONFLICT`` via their dialect
        inserts; any other dialect falls back to select-then-write.
        """
        dialect = self._engine.dialect.name
        if dialect in ("postgresql", "sqlite"):
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert

            dialect_insert = pg_insert if dialect == "postgresql" else sqlite_insert
            conn.execute(
                dialect_insert(table)
                .values(**values)
                .on_conflict_do_update(index_elements=["id"], set_=values)
            )
            return
        try:
            conn.execute(table.insert().values(**values))
        except IntegrityError:
            # Non ON CONFLICT dialect: unique-key collision → convert to UPDATE.
            conn.execute(table.update().where(table.c.id == task_id).values(**values))

    def get(self, task_id: uuid.UUID) -> Task | None:
        table = self._table()
        with self._engine.connect() as conn:
            row = conn.execute(
                table.select().where(table.c.id == task_id)
            ).fetchone()
        return self._to_task(row) if row is not None else None

    def delete(self, task_id: uuid.UUID) -> bool:
        table = self._table()
        with self._engine.begin() as conn:
            result = conn.execute(table.delete().where(table.c.id == task_id))
        return bool(result.rowcount)

    def all(self) -> list[Task]:
        table = self._table()
        with self._engine.connect() as conn:
            rows = conn.execute(table.select()).fetchall()
        return [self._to_task(row) for row in rows]

    @staticmethod
    def _to_task(row: Any) -> Task:
        # SQLite stores TIMESTAMP(OFFSET) naive; normalize to UTC on read so
        # callers always see tz-aware datetimes (PG returns them natively).
        def _aware(value: Any) -> Any:
            from datetime import UTC, datetime

            if isinstance(value, datetime) and value.tzinfo is None:
                return value.replace(tzinfo=UTC)
            return value

        return Task(
            id=row.id,
            user_id=row.user_id,
            title=row.title,
            description=row.description,
            project=row.project,
            tags=list(row.tags or []),
            priority=int(row.priority),
            status=row.status,
            due_date=_aware(row.due_date),
            reminder_at=_aware(row.reminder_at),
            source=row.source,
            linked_knowledge_ids=list(row.linked_knowledge_ids or []),
            linked_calendar_event_id=row.linked_calendar_event_id,
            approval_id=row.approval_id,
            parent_task_id=row.parent_task_id,
            created_at=_aware(row.created_at),
            updated_at=_aware(row.updated_at),
            completed_at=_aware(row.completed_at),
        )
