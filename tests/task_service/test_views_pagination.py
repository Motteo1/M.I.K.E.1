"""Item 4: due/overdue views + deterministic pagination (task capability).

Adds to ``TaskService``:

  - ``list_due(user_id, *, now, within_days=0)`` — open tasks due in the
    window [start_of_day(now), end_of_day(now + within_days)]; mirrors
    digest.py's day-window + open-status semantics exactly (one definition
    of "due" shared by the service and the n8n digest);
  - ``list_overdue(user_id, *, now)`` — open tasks whose due_date is
    before start_of_day(now), oldest first;
  - ``list_tasks_paged(flt, *, page, page_size)`` — TaskPage over the
    existing TaskFilter with a total, has_next, and a deterministic
    ordering (due_date None-last, then priority, then created_at, then id)
    so no item is duplicated or skipped across page boundaries.

Both views are user-scoped by construction (Item 2b invariant) and never
mutate. ``TaskValidationError`` guards page/page_size bounds.

Red-first: verified against the pre-Item-4 tree (list_due/list_overdue/
list_tasks_paged/TaskPage do not exist).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from services.task_service.service import (
    NotFoundError,
    Task,
    TaskFilter,
    TaskService,
    TaskValidationError,
)

NOW = datetime(2026, 9, 25, 15, 0, tzinfo=UTC)


def _svc_with(*tasks: Task) -> TaskService:
    svc = TaskService()
    for t in tasks:
        svc._repo.add(t)
    return svc


def _mk(
    title: str,
    user_id: uuid.UUID,
    *,
    due: datetime | None = None,
    status: str = "todo",
    priority: int = 2,
    parent: uuid.UUID | None = None,
    created: datetime | None = None,
) -> Task:
    return Task(
        id=uuid.uuid4(),
        user_id=user_id,
        title=title,
        due_date=due,
        status=status,
        priority=priority,
        parent_task_id=parent,
        created_at=created or NOW,
        updated_at=created or NOW,
    )


# ── list_due ─────────────────────────────────────────────────────────────


class TestListDue:
    def test_includes_due_today_excludes_later_within_zero_days(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("today", user, due=NOW.replace(hour=9)),
            _mk("tomorrow", user, due=NOW + timedelta(days=1)),
        )
        got = svc.list_due(user, now=NOW)
        assert [t.title for t in got] == ["today"]

    def test_within_days_extends_window(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("today", user, due=NOW.replace(hour=9)),
            _mk("in3", user, due=NOW + timedelta(days=3)),
            _mk("in10", user, due=NOW + timedelta(days=10)),
        )
        got = svc.list_due(user, now=NOW, within_days=7)
        assert [t.title for t in got] == ["today", "in3"]

    def test_excludes_done_and_cancelled(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("done-today", user, due=NOW.replace(hour=9), status="done"),
            _mk("cancelled-today", user, due=NOW.replace(hour=9), status="cancelled"),
            _mk("open", user, due=NOW.replace(hour=9)),
        )
        got = svc.list_due(user, now=NOW)
        assert [t.title for t in got] == ["open"]

    def test_excludes_tasks_without_due_date_and_overdue(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("no-due", user, due=None),
            _mk("past", user, due=NOW - timedelta(days=2)),
            _mk("today", user, due=NOW.replace(hour=9)),
        )
        got = svc.list_due(user, now=NOW)
        assert [t.title for t in got] == ["today"]

    def test_sorted_by_due_then_priority(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("b", user, due=NOW.replace(hour=10), priority=1),
            _mk("a", user, due=NOW.replace(hour=9), priority=4),
            _mk("c", user, due=NOW.replace(hour=10), priority=2),
        )
        got = svc.list_due(user, now=NOW)
        assert [t.title for t in got] == ["a", "c", "b"]

    def test_scoped_to_user(self) -> None:
        alice, bob = uuid.uuid4(), uuid.uuid4()
        svc = _svc_with(
            _mk("alice-today", alice, due=NOW.replace(hour=9)),
            _mk("bob-today", bob, due=NOW.replace(hour=9)),
        )
        got = svc.list_due(alice, now=NOW)
        assert [t.title for t in got] == ["alice-today"]

    def test_naive_now_treated_as_utc(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(_mk("today", user, due=NOW.replace(hour=9)))
        got = svc.list_due(user, now=NOW.replace(tzinfo=None))
        assert [t.title for t in got] == ["today"]

    def test_include_children_default_off(self) -> None:
        user = uuid.uuid4()
        parent = _mk("parent", user, due=NOW.replace(hour=9))
        child = _mk("child", user, due=NOW.replace(hour=9), parent=parent.id)
        svc = _svc_with(parent, child)
        assert [t.title for t in svc.list_due(user, now=NOW)] == ["parent"]


# ── list_overdue ─────────────────────────────────────────────────────────


class TestListOverdue:
    def test_past_due_open_only_oldest_first(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("old", user, due=NOW - timedelta(days=5)),
            _mk("recent", user, due=NOW - timedelta(days=1)),
            _mk("today", user, due=NOW.replace(hour=9)),
            _mk("done", user, due=NOW - timedelta(days=3), status="done"),
        )
        got = svc.list_overdue(user, now=NOW)
        assert [t.title for t in got] == ["old", "recent"]

    def test_scoped_to_user_and_sorted(self) -> None:
        alice, bob = uuid.uuid4(), uuid.uuid4()
        svc = _svc_with(
            _mk("a-old", alice, due=NOW - timedelta(days=9)),
            _mk("a-new", alice, due=NOW - timedelta(days=2)),
            _mk("b-old", bob, due=NOW - timedelta(days=9)),
        )
        got = svc.list_overdue(alice, now=NOW)
        assert [t.title for t in got] == ["a-old", "a-new"]


# ── pagination ───────────────────────────────────────────────────────────


class TestListTasksPaged:
    def _seed(self, user: uuid.UUID, n: int) -> TaskService:
        svc = TaskService()
        for i in range(n):
            svc._repo.add(
                _mk(
                    f"t{i:02d}",
                    user,
                    due=NOW.replace(hour=9) + timedelta(minutes=i),
                    created=NOW + timedelta(seconds=i),
                )
            )
        return svc

    def test_returns_page_shape(self) -> None:
        from services.task_service.service import TaskPage

        user = uuid.uuid4()
        svc = self._seed(user, 5)
        flt = TaskFilter(user_id=user)
        page = svc.list_tasks_paged(flt, page=2, page_size=2)
        assert isinstance(page, TaskPage)
        assert [t.title for t in page.items] == ["t02", "t03"]
        assert page.total == 5
        assert page.page == 2
        assert page.page_size == 2
        assert page.has_next is True

    def test_last_page_has_next_false(self) -> None:
        user = uuid.uuid4()
        svc = self._seed(user, 5)
        page = svc.list_tasks_paged(TaskFilter(user_id=user), page=3, page_size=2)
        assert [t.title for t in page.items] == ["t04"]
        assert page.has_next is False

    def test_beyond_last_page_is_empty_not_error(self) -> None:
        user = uuid.uuid4()
        svc = self._seed(user, 3)
        page = svc.list_tasks_paged(TaskFilter(user_id=user), page=9, page_size=2)
        assert page.items == []
        assert page.total == 3
        assert page.has_next is False

    def test_no_duplicates_or_gaps_across_pages(self) -> None:
        user = uuid.uuid4()
        svc = self._seed(user, 7)
        seen: list[str] = []
        page_no = 1
        while True:
            pg = svc.list_tasks_paged(TaskFilter(user_id=user), page=page_no, page_size=3)
            seen.extend(t.title for t in pg.items)
            if not pg.has_next:
                break
            page_no += 1
        assert seen == [f"t{i:02d}" for i in range(7)]

    def test_respects_filter_fields(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(
            _mk("open", user, due=NOW.replace(hour=9)),
            _mk("done", user, due=NOW.replace(hour=9), status="done"),
        )
        page = svc.list_tasks_paged(
            TaskFilter(user_id=user, status="todo"), page=1, page_size=10
        )
        assert [t.title for t in page.items] == ["open"]
        assert page.total == 1

    def test_invalid_page_and_size_rejected(self) -> None:
        user = uuid.uuid4()
        svc = self._seed(user, 2)
        flt = TaskFilter(user_id=user)
        with pytest.raises(TaskValidationError):
            svc.list_tasks_paged(flt, page=0, page_size=2)
        with pytest.raises(TaskValidationError):
            svc.list_tasks_paged(flt, page=1, page_size=0)
        with pytest.raises(TaskValidationError):
            svc.list_tasks_paged(flt, page=1, page_size=101)

    def test_works_over_sqlalchemy_repo(self) -> None:
        """Pagination composes with the Item 2a durable repository."""
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool

        from mike_common.db import Base
        from services.task_service.db_repo import SqlAlchemyTaskRepository

        eng = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(eng)
        try:
            user = uuid.uuid4()
            svc = TaskService(repo=SqlAlchemyTaskRepository(eng))  # type: ignore[arg-type]
            for i in range(5):
                svc.create(
                    user_id=user,
                    title=f"durable {i}",
                    due_date=NOW.replace(hour=9) + timedelta(minutes=i),
                )
            pg1 = svc.list_tasks_paged(TaskFilter(user_id=user), page=1, page_size=3)
            pg2 = svc.list_tasks_paged(TaskFilter(user_id=user), page=2, page_size=3)
            assert pg1.total == 5 and pg2.total == 5
            assert len(pg1.items) == 3 and len(pg2.items) == 2
            titles = [t.title for t in pg1.items] + [t.title for t in pg2.items]
            assert sorted(titles) == sorted(f"durable {i}" for i in range(5))
        finally:
            eng.dispose()


# ── regression guards ────────────────────────────────────────────────────


class TestRegressionGuards:
    def test_existing_list_tasks_unchanged(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(_mk("a", user, due=NOW.replace(hour=9)))
        assert [t.title for t in svc.list_tasks(TaskFilter(user_id=user))] == ["a"]

    def test_views_do_not_mutate(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(_mk("a", user, due=NOW.replace(hour=9)))
        svc.list_due(user, now=NOW)
        svc.list_overdue(user, now=NOW)
        svc.list_tasks_paged(TaskFilter(user_id=user), page=1, page_size=5)
        assert len(svc.list_tasks_for_user(user)) == 1

    def test_scoped_mutations_still_work_after_change(self) -> None:
        user = uuid.uuid4()
        svc = _svc_with(_mk("a", user, due=NOW.replace(hour=9)))
        task = svc.list_due(user, now=NOW)[0]
        svc.complete_scoped(user, task.id)
        assert svc.get(task.id).status == "done"
        with pytest.raises(NotFoundError):
            svc.complete_scoped(uuid.uuid4(), task.id)
