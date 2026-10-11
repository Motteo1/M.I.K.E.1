"""Digest integration for schedule-manager conflicts (P6-T08 Phase B)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.calendar_service.schedule_manager import Conflict, ConflictSeverity
from services.task_service.digest import ConflictDigestInfo, DigestBuilder
from services.task_service.service import TaskRepository, TaskService


@pytest.fixture()
def svc() -> TaskService:
    return TaskService(repo=TaskRepository())


@pytest.fixture()
def user() -> uuid.UUID:
    return uuid.uuid4()


def test_conflict_digest_empty_report(svc: TaskService, user: uuid.UUID) -> None:
    line = DigestBuilder(svc).conflict_digest(conflicts=[])
    assert line == "No schedule conflicts."


def test_conflict_digest_skips_when_not_fetched(svc: TaskService, user: uuid.UUID) -> None:
    assert DigestBuilder(svc).conflict_digest(conflicts=None) == ""


def test_conflict_digest_reports_hard_soft_tier2(
    svc: TaskService, user: uuid.UUID
) -> None:
    now = datetime(2026, 10, 9, 9, 0, tzinfo=UTC)
    c1 = Conflict(
        activity_id=str(uuid.uuid4()),
        title="Fixed call",
        severity=ConflictSeverity.HARD,
        tier_required=1,
        desired_window=(now, now),
    )
    c2 = Conflict(
        activity_id=str(uuid.uuid4()),
        title="Synced push",
        severity=ConflictSeverity.SOFT,
        tier_required=2,
        desired_window=(now, now),
    )
    line = DigestBuilder(svc).conflict_digest(conflicts=[c1, c2])
    assert "2 (1 hard, 1 soft)" in line
    assert "1 require standard approval (synced)" in line


def test_conflict_digest_standalone_renderer_matches_builder() -> None:
    assert ConflictDigestInfo.render(2, 1, 1) == (
        "Schedule conflicts: 3 (2 hard, 1 soft)\n  1 require standard approval (synced)"
    )
    assert ConflictDigestInfo.render(0, 0, 0) == "No schedule conflicts."
