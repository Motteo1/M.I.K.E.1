"""Item 2: SQLAlchemy TaskRepository + ownership-scoped service methods.

Item 2a (persistence): ``SqlAlchemyTaskRepository`` implements the existing
``TaskRepository`` seam over a real SQLAlchemy engine — tasks survive
restarts in production, while every dict-backed unit test keeps passing.

Item 2b (defense-in-depth): every mutating ``TaskService`` call takes an
explicit ``user_id`` and refuses to touch another user's task (mirrors the
P3-T11 D2/D3 API-layer scoping at the service layer, so non-API writers
cannot bypass ownership).

Red-first: verified against the pre-Item-2 tree (no db repo module; the
ownership-scoped methods do not exist).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from mike_common.db import Base
from services.task_service.service import (
    NotFoundError,
    Task,
    TaskFilter,
    TaskService,
)

# ── fixtures ─────────────────────────────────────────────────────────────


@pytest.fixture()
def engine() -> Any:
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine: Any) -> Any:
    sess = Session(engine)
    yield sess
    sess.close()


@pytest.fixture()
def alice_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def bob_id() -> uuid.UUID:
    return uuid.uuid4()


# ── Item 2a: SQLAlchemy-backed repository ────────────────────────────────


class TestSqlAlchemyTaskRepository:
    def test_module_exists(self) -> None:
        from services.task_service.db_repo import SqlAlchemyTaskRepository  # noqa: F401

    def test_add_and_get_round_trip(self, engine: Any) -> None:
        from services.task_service.db_repo import SqlAlchemyTaskRepository

        repo = SqlAlchemyTaskRepository(engine)
        task_id = uuid.uuid4()
        user_id = uuid.uuid4()
        due = datetime(2026, 10, 1, 17, 0, tzinfo=UTC)
        task = Task(
            id=task_id,
            user_id=user_id,
            title="Ship the thing",
            tags=["ops"],
            priority=3,
            status="todo",
            due_date=due,
        )
        repo.add(task)
        loaded = repo.get(task_id)
        assert loaded is not None
        assert loaded.title == "Ship the thing"
        assert loaded.tags == ["ops"]
        assert loaded.priority == 3
        assert loaded.due_date == due
        assert loaded.user_id == user_id

    def test_persists_across_sessions(self, engine: Any) -> None:
        """The whole point: tasks survive a process/session boundary."""
        from services.task_service.db_repo import SqlAlchemyTaskRepository

        repo1 = SqlAlchemyTaskRepository(engine)
        task_id = uuid.uuid4()
        repo1.add(
            Task(id=task_id, user_id=uuid.uuid4(), title="survives restart")
        )

        repo2 = SqlAlchemyTaskRepository(engine)  # fresh instance, same engine
        loaded = repo2.get(task_id)
        assert loaded is not None
        assert loaded.title == "survives restart"

    def test_update_via_add(self, engine: Any) -> None:
        from services.task_service.db_repo import SqlAlchemyTaskRepository

        repo = SqlAlchemyTaskRepository(engine)
        task_id = uuid.uuid4()
        repo.add(Task(id=task_id, user_id=uuid.uuid4(), title="before"))
        repo.add(Task(id=task_id, user_id=uuid.uuid4(), title="after"))
        loaded = repo.get(task_id)
        assert loaded is not None
        assert loaded.title == "after"

    def test_delete_and_all(self, engine: Any) -> None:
        from services.task_service.db_repo import SqlAlchemyTaskRepository

        repo = SqlAlchemyTaskRepository(engine)
        user_id = uuid.uuid4()
        t1 = uuid.uuid4()
        t2 = uuid.uuid4()
        repo.add(Task(id=t1, user_id=user_id, title="one"))
        repo.add(Task(id=t2, user_id=user_id, title="two"))
        assert len(repo.all()) == 2
        assert repo.delete(t1) is True
        assert repo.delete(t1) is False
        assert [t.id for t in repo.all()] == [t2]

    def test_service_over_sql_repo_end_to_end(self, engine: Any) -> None:
        """TaskService behaves identically over the SQL repo."""
        from services.task_service.db_repo import SqlAlchemyTaskRepository

        svc = TaskService(repo=SqlAlchemyTaskRepository(engine))  # type: ignore[arg-type]
        user_id = uuid.uuid4()
        task = svc.create(user_id=user_id, title="via service", priority=4)
        got = svc.get(task.id)
        assert got.title == "via service"
        svc.complete(task.id)
        assert svc.get(task.id).status == "done"


# ── Item 2b: ownership-scoped mutations ──────────────────────────────────


class TestOwnershipScopedMutations:
    def test_update_scoped_rejects_foreign_task(self) -> None:
        svc = TaskService()
        alice = uuid.uuid4()
        bob = uuid.uuid4()
        task = svc.create(user_id=alice, title="alice's task")
        with pytest.raises(NotFoundError):
            svc.update_scoped(bob, task.id, title="bob was here")
        assert svc.get(task.id).title == "alice's task"

    def test_update_scoped_allows_owner(self) -> None:
        svc = TaskService()
        alice = uuid.uuid4()
        task = svc.create(user_id=alice, title="before")
        updated = svc.update_scoped(alice, task.id, title="after")
        assert updated.title == "after"

    def test_complete_scoped_rejects_foreign_task(self) -> None:
        svc = TaskService()
        alice = uuid.uuid4()
        bob = uuid.uuid4()
        task = svc.create(user_id=alice, title="alice's")
        with pytest.raises(NotFoundError):
            svc.complete_scoped(bob, task.id)
        assert svc.get(task.id).status == "todo"

    def test_delete_scoped_rejects_foreign_task(self) -> None:
        svc = TaskService()
        alice = uuid.uuid4()
        bob = uuid.uuid4()
        task = svc.create(user_id=alice, title="alice's")
        with pytest.raises(NotFoundError):
            svc.delete_scoped(bob, task.id)
        assert svc.get(task.id) is not None

    def test_delete_scoped_owner_cascades_children(self) -> None:
        svc = TaskService()
        alice = uuid.uuid4()
        parent = svc.create(user_id=alice, title="parent")
        child = svc.create(user_id=alice, title="child", parent_task_id=parent.id)
        svc.delete_scoped(alice, parent.id)
        with pytest.raises(NotFoundError):
            svc.get(child.id)

    def test_foreign_parent_scoping_on_create_unchanged(self) -> None:
        """create() already validates parent ownership — regression guard."""
        svc = TaskService()
        alice = uuid.uuid4()
        bob = uuid.uuid4()
        parent = svc.create(user_id=alice, title="parent")
        with pytest.raises(NotFoundError):
            svc.create(user_id=bob, title="child", parent_task_id=parent.id)

    def test_scoped_filter_still_works_after_change(self) -> None:
        svc = TaskService()
        alice = uuid.uuid4()
        task = svc.create(user_id=alice, title="t", tags=["x"])
        svc.update_scoped(alice, task.id, status="in_progress")
        flt = TaskFilter(user_id=alice, status="in_progress")
        assert [t.id for t in svc.list_tasks(flt)] == [task.id]


def _unused(*args: object) -> None:  # pragma: no cover
    _ = args
