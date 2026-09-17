"""Task CRUD + subtask tests (ARCHITECTURE.md §2.11).

Covers: create/list/get/update/delete/complete, subtask creation with
parent validation, cycle detection, `linked_knowledge_ids` population,
status transitions, and the INDEX(user_id, status, due_date) query paths.
Storage is a dict-backed repository so tests never touch Postgres.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.task_service.service import (
    CycleError,
    NotFoundError,
    TaskFilter,
    TaskRepository,
    TaskService,
    TaskValidationError,
)


def _uid() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def user() -> uuid.UUID:
    return _uid()


@pytest.fixture()
def svc() -> TaskService:
    return TaskService(repo=TaskRepository())


class TestCreate:
    def test_create_minimal(self, svc: TaskService, user: uuid.UUID) -> None:
        task = svc.create(user_id=user, title="hello")
        assert task.title == "hello"
        assert task.status == "todo"
        assert task.priority == 2
        assert task.tags == []
        assert task.linked_knowledge_ids == []
        assert task.source == "manual"
        assert task.parent_task_id is None

    def test_title_required(self, svc: TaskService, user: uuid.UUID) -> None:
        with pytest.raises(TaskValidationError):
            svc.create(user_id=user, title="   ")

    def test_title_max_512(self, svc: TaskService, user: uuid.UUID) -> None:
        with pytest.raises(TaskValidationError):
            svc.create(user_id=user, title="x" * 513)

    def test_priority_range_1_to_4(self, svc: TaskService, user: uuid.UUID) -> None:
        with pytest.raises(TaskValidationError):
            svc.create(user_id=user, title="x", priority=0)
        with pytest.raises(TaskValidationError):
            svc.create(user_id=user, title="x", priority=5)

    def test_valid_status_values(self, svc: TaskService, user: uuid.UUID) -> None:
        with pytest.raises(TaskValidationError):
            svc.create(user_id=user, title="x", status="banana")

    def test_valid_source_values(self, svc: TaskService, user: uuid.UUID) -> None:
        with pytest.raises(TaskValidationError):
            svc.create(user_id=user, title="x", source="carrier-pigeon")

    def test_create_from_parsed_llm_output(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        from services.task_service.parser import ParsedTask

        parsed = ParsedTask(title="ship it", priority=3, tags=["rel"])
        task = svc.create(
            user_id=user,
            title=parsed.title,
            priority=parsed.priority,
            tags=parsed.tags,
            source="llm",
        )
        assert task.source == "llm"


class TestSubtasks:
    def test_subtask_links_parent(self, svc: TaskService, user: uuid.UUID) -> None:
        parent = svc.create(user_id=user, title="parent")
        child = svc.create(user_id=user, title="child", parent_task_id=parent.id)
        assert child.parent_task_id == parent.id

    def test_parent_must_exist(self, svc: TaskService, user: uuid.UUID) -> None:
        with pytest.raises(NotFoundError):
            svc.create(user_id=user, title="orphan", parent_task_id=_uid())

    def test_parent_must_belong_to_user(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        other = svc.create(user_id=_uid(), title="someone else's")
        with pytest.raises(NotFoundError):
            svc.create(user_id=user, title="sneaky", parent_task_id=other.id)

    def test_cycle_detection_rejects_self_parent(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        task = svc.create(user_id=user, title="loop")
        with pytest.raises(CycleError):
            svc.update(task.id, parent_task_id=task.id)

    def test_cycle_detection_rejects_ancestor(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        parent = svc.create(user_id=user, title="p")
        child = svc.create(user_id=user, title="c", parent_task_id=parent.id)
        grandchild = svc.create(user_id=user, title="g", parent_task_id=child.id)
        with pytest.raises(CycleError):
            svc.update(parent.id, parent_task_id=grandchild.id)

    def test_list_subtasks(self, svc: TaskService, user: uuid.UUID) -> None:
        parent = svc.create(user_id=user, title="p")
        svc.create(user_id=user, title="c1", parent_task_id=parent.id)
        svc.create(user_id=user, title="c2", parent_task_id=parent.id)
        svc.create(user_id=user, title="unrelated")
        subs = svc.list_subtasks(parent.id)
        assert sorted(t.title for t in subs) == ["c1", "c2"]


class TestStatusTransitions:
    def test_complete_sets_completed_at(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        task = svc.create(user_id=user, title="finish")
        done = svc.complete(task.id)
        assert done.status == "done"
        assert done.completed_at is not None

    def test_complete_is_idempotent(self, svc: TaskService, user: uuid.UUID) -> None:
        task = svc.create(user_id=user, title="finish")
        svc.complete(task.id)
        again = svc.complete(task.id)
        assert again.status == "done"

    def test_complete_rejected_from_cancelled(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        task = svc.create(user_id=user, title="gone")
        svc.update(task.id, status="cancelled")
        with pytest.raises(TaskValidationError):
            svc.complete(task.id)

    def test_status_change_updates_timestamp(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        task = svc.create(user_id=user, title="tick")
        before = task.updated_at
        updated = svc.update(task.id, status="in_progress")
        assert updated.status == "in_progress"
        assert updated.updated_at >= before


class TestKnowledgeLinks:
    def test_linked_knowledge_ids_populate(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        kb1, kb2 = _uid(), _uid()
        task = svc.create(
            user_id=user, title="linked", linked_knowledge_ids=[kb1, kb2]
        )
        assert task.linked_knowledge_ids == [kb1, kb2]

    def test_update_linked_knowledge_ids(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        task = svc.create(user_id=user, title="linked")
        kb = _uid()
        updated = svc.update(task.id, linked_knowledge_ids=[kb])
        assert updated.linked_knowledge_ids == [kb]

    def test_add_knowledge_link_append(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        kb1, kb2 = _uid(), _uid()
        task = svc.create(user_id=user, title="linked", linked_knowledge_ids=[kb1])
        updated = svc.add_knowledge_link(task.id, kb2)
        assert kb1 in updated.linked_knowledge_ids
        assert kb2 in updated.linked_knowledge_ids


class TestFilters:
    def test_filter_by_status_and_due(self, svc: TaskService, user: uuid.UUID) -> None:
        t_due = svc.create(user_id=user, title="due soon", due_date=datetime(2026, 9, 20, tzinfo=UTC))
        svc.create(user_id=user, title="no due")
        got = svc.list_tasks(
            TaskFilter(user_id=user, due_before=datetime(2026, 9, 21, tzinfo=UTC))
        )
        assert [t.id for t in got] == [t_due.id]

    def test_filter_by_project(self, svc: TaskService, user: uuid.UUID) -> None:
        t = svc.create(user_id=user, title="proj", project="mike")
        svc.create(user_id=user, title="other", project="home")
        got = svc.list_tasks(TaskFilter(user_id=user, project="mike"))
        assert [t2.id for t2 in got] == [t.id]

    def test_filter_by_tag(self, svc: TaskService, user: uuid.UUID) -> None:
        t = svc.create(user_id=user, title="tagged", tags=["infra"])
        svc.create(user_id=user, title="plain")
        got = svc.list_tasks(TaskFilter(user_id=user, tag="infra"))
        assert [t2.id for t2 in got] == [t.id]

    def test_overdue_filter(self, svc: TaskService, user: uuid.UUID) -> None:
        past = svc.create(user_id=user, title="late", due_date=datetime(2026, 9, 1, tzinfo=UTC))
        svc.create(user_id=user, title="future", due_date=datetime(2026, 10, 1, tzinfo=UTC))
        got = svc.list_tasks(
            TaskFilter(user_id=user, due_before=datetime(2026, 9, 10, tzinfo=UTC))
        )
        assert [t2.id for t2 in got] == [past.id]

    def test_isolation_between_users(self, svc: TaskService) -> None:
        u1, u2 = _uid(), _uid()
        svc.create(user_id=u1, title="mine")
        svc.create(user_id=u2, title="theirs")
        assert [t.title for t in svc.list_tasks(TaskFilter(user_id=u1))] == ["mine"]

    def test_get_missing_raises(self, svc: TaskService) -> None:
        with pytest.raises(NotFoundError):
            svc.get(_uid())

    def test_delete(self, svc: TaskService, user: uuid.UUID) -> None:
        task = svc.create(user_id=user, title="temp")
        svc.delete(task.id)
        with pytest.raises(NotFoundError):
            svc.get(task.id)

    def test_delete_parent_cascades_children(
        self, svc: TaskService, user: uuid.UUID
    ) -> None:
        parent = svc.create(user_id=user, title="p")
        child = svc.create(user_id=user, title="c", parent_task_id=parent.id)
        svc.delete(parent.id)
        with pytest.raises(NotFoundError):
            svc.get(child.id)


class TestReminder:
    def test_reminder_at_settable(self, svc: TaskService, user: uuid.UUID) -> None:
        when = datetime(2026, 9, 20, 8, 0, tzinfo=UTC)
        task = svc.create(user_id=user, title="remind", reminder_at=when)
        assert task.reminder_at == when
