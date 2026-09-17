"""n8n daily digest tests (task-board P2-T13 acceptance).

The digest is the email Telegram-less summary n8n's daily cron pulls:
tasks due today, overdue tasks, and completed-yesterday counts.
Rendering is deterministic — snapshot-friendly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from services.task_service.digest import DigestBuilder
from services.task_service.service import TaskRepository, TaskService


@pytest.fixture()
def user() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture()
def svc() -> TaskService:
    return TaskService(repo=TaskRepository())


def test_digest_due_today(svc: TaskService, user: uuid.UUID) -> None:
    today = datetime(2026, 9, 17, 15, 0, tzinfo=UTC)
    svc.create(user_id=user, title="due today", due_date=today)
    digest = DigestBuilder(svc).build(user_id=user, now=datetime(2026, 9, 17, 9, 0, tzinfo=UTC))
    assert [t.title for t in digest.due_today] == ["due today"]
    assert digest.overdue == []
    assert digest.completed_yesterday == 0


def test_digest_overdue(svc: TaskService, user: uuid.UUID) -> None:
    svc.create(
        user_id=user,
        title="late",
        due_date=datetime(2026, 9, 10, tzinfo=UTC),
    )
    digest = DigestBuilder(svc).build(user_id=user, now=datetime(2026, 9, 17, 9, 0, tzinfo=UTC))
    assert [t.title for t in digest.overdue] == ["late"]


def test_digest_completed_yesterday_count(svc: TaskService, user: uuid.UUID) -> None:
    svc.create(user_id=user, title="done 1")
    svc.create(user_id=user, title="done 2")
    for t in svc.list_tasks_for_user(user):
        svc.complete(t.id, at=datetime(2026, 9, 16, 18, 0, tzinfo=UTC))
    svc.create(user_id=user, title="done today")
    svc.complete(
        next(t for t in svc.list_tasks_for_user(user) if t.title == "done today").id,
        at=datetime(2026, 9, 17, 8, 0, tzinfo=UTC),
    )
    digest = DigestBuilder(svc).build(user_id=user, now=datetime(2026, 9, 17, 9, 0, tzinfo=UTC))
    assert digest.completed_yesterday == 2


def test_digest_excludes_other_users(svc: TaskService) -> None:
    u1, u2 = uuid.uuid4(), uuid.uuid4()
    svc.create(user_id=u2, title="not mine", due_date=datetime(2026, 9, 17, tzinfo=UTC))
    digest = DigestBuilder(svc).build(user_id=u1, now=datetime(2026, 9, 17, 9, 0, tzinfo=UTC))
    assert digest.due_today == []
    assert digest.overdue == []


def test_digest_excludes_done_tasks_from_due(
    svc: TaskService, user: uuid.UUID
) -> None:
    t = svc.create(user_id=user, title="already done", due_date=datetime(2026, 9, 17, tzinfo=UTC))
    svc.complete(t.id)
    digest = DigestBuilder(svc).build(user_id=user, now=datetime(2026, 9, 17, 9, 0, tzinfo=UTC))
    assert digest.due_today == []


def test_digest_render_deterministic(svc: TaskService, user: uuid.UUID) -> None:
    svc.create(
        user_id=user,
        title="overdue thing",
        priority=3,
        due_date=datetime(2026, 9, 12, tzinfo=UTC),
    )
    svc.create(
        user_id=user,
        title="today thing",
        due_date=datetime(2026, 9, 17, 17, 0, tzinfo=UTC),
    )
    now = datetime(2026, 9, 17, 9, 0, tzinfo=UTC)
    digest = DigestBuilder(svc).build(user_id=user, now=now)
    rendered = digest.render()
    assert rendered == digest.render()
    assert "today thing" in rendered
    assert "overdue thing" in rendered


def test_digest_empty_renders_placeholder(svc: TaskService, user: uuid.UUID) -> None:
    digest = DigestBuilder(svc).build(user_id=user, now=datetime(2026, 9, 17, 9, 0, tzinfo=UTC))
    text = digest.render()
    assert "No tasks" in text


def test_reminders_due_window(svc: TaskService, user: uuid.UUID) -> None:
    svc.create(
        user_id=user,
        title="remind me",
        reminder_at=datetime(2026, 9, 17, 9, 30, tzinfo=UTC),
    )
    digest_builder = DigestBuilder(svc)
    due = digest_builder.reminders_between(
        user_id=user,
        start=datetime(2026, 9, 17, 9, 0, tzinfo=UTC),
        end=datetime(2026, 9, 17, 10, 0, tzinfo=UTC),
    )
    assert [t.title for t in due] == ["remind me"]


def test_no_open_tasks_after_window(
    svc: TaskService, user: uuid.UUID
) -> None:
    _ = timedelta  # keep import meaningful if window tests evolve
    svc.create(user_id=user, title="quiet", reminder_at=datetime(2026, 9, 17, 11, 0, tzinfo=UTC))
    digest_builder = DigestBuilder(svc)
    due = digest_builder.reminders_between(
        user_id=user,
        start=datetime(2026, 9, 17, 9, 0, tzinfo=UTC),
        end=datetime(2026, 9, 17, 10, 0, tzinfo=UTC),
    )
    assert due == []
