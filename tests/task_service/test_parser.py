"""NLP task parsing tests (ARCHITECTURE.md §2.11, §5).

Task creation via natural language lands at approval Tier 1 (Quick); Mike
extracts the priority and due date.  The parser is deterministic rule-based
token scanning with an injectable clock — no LLM is required for the unit
tests, but the same output contract is what an LLM backend must satisfy.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from services.task_service.parser import (
    ParsedTask,
    TaskParseError,
    parse_task_text,
)


@pytest.fixture()
def now() -> datetime:
    return datetime(2026, 9, 17, 9, 0, 0, tzinfo=UTC)


class TestDueDateExtraction:
    def test_by_friday(self, now: datetime) -> None:
        parsed = parse_task_text("Add a task: ship the parser by Friday", now=now)
        # 2026-09-17 is a Thursday; Friday is the next day.
        assert parsed.due_date is not None
        assert parsed.due_date.date() == (now + timedelta(days=1)).date()
        assert parsed.title == "ship the parser"

    def test_tomorrow(self, now: datetime) -> None:
        parsed = parse_task_text("remind me to water the plants tomorrow", now=now)
        assert parsed.due_date is not None
        assert parsed.due_date.date() == (now + timedelta(days=1)).date()
        assert "water the plants" in parsed.title

    def test_next_week(self, now: datetime) -> None:
        parsed = parse_task_text("review PR next week", now=now)
        assert parsed.due_date is not None
        assert parsed.due_date.date() == (now + timedelta(days=7)).date()

    def test_in_days(self, now: datetime) -> None:
        parsed = parse_task_text("rotate backups in 3 days", now=now)
        assert parsed.due_date is not None
        assert parsed.due_date.date() == (now + timedelta(days=3)).date()
        assert "rotate backups" in parsed.title

    def test_explicit_iso_date(self, now: datetime) -> None:
        parsed = parse_task_text("file taxes by 2026-10-15", now=now)
        assert parsed.due_date is not None
        assert parsed.due_date.date().isoformat() == "2026-10-15"

    def test_no_date_leaves_due_none(self, now: datetime) -> None:
        parsed = parse_task_text("write more tests", now=now)
        assert parsed.due_date is None

    def test_yesterday_is_not_a_due_date(self, now: datetime) -> None:
        parsed = parse_task_text("follow up on yesterday's incident", now=now)
        assert parsed.due_date is None


class TestPriorityExtraction:
    def test_explicit_low(self, now: datetime) -> None:
        parsed = parse_task_text("clean desk low priority", now=now)
        assert parsed.priority == 1

    def test_explicit_medium(self, now: datetime) -> None:
        parsed = parse_task_text("medium priority: reorder filters", now=now)
        assert parsed.priority == 2

    def test_explicit_high(self, now: datetime) -> None:
        parsed = parse_task_text("high priority — fix the leak in runner", now=now)
        assert parsed.priority == 3

    def test_explicit_critical(self, now: datetime) -> None:
        parsed = parse_task_text("CRITICAL: rotate leaked API key", now=now)
        assert parsed.priority == 4

    def test_p3_shorthand(self, now: datetime) -> None:
        parsed = parse_task_text("p3 update changelog", now=now)
        assert parsed.priority == 3

    def test_default_is_medium(self, now: datetime) -> None:
        parsed = parse_task_text("sharpen pencils", now=now)
        assert parsed.priority == 2


class TestTagAndProjectExtraction:
    def test_hash_tags(self, now: datetime) -> None:
        parsed = parse_task_text("deploy dashboard #infra #deploy", now=now)
        assert parsed.tags == ["infra", "deploy"]

    def test_project_prefix(self, now: datetime) -> None:
        parsed = parse_task_text("[mike] audit cron jobs", now=now)
        assert parsed.project == "mike"
        assert parsed.title == "audit cron jobs"

    def test_no_project(self, now: datetime) -> None:
        parsed = parse_task_text("audit cron jobs", now=now)
        assert parsed.project is None


class TestSourceAndValidation:
    def test_source_defaults_to_llm(self, now: datetime) -> None:
        parsed = parse_task_text("do the thing", now=now)
        assert parsed.source == "llm"

    def test_source_override_manual(self, now: datetime) -> None:
        parsed = parse_task_text("do the thing", now=now, source="manual")
        assert parsed.source == "manual"

    def test_blank_text_raises(self, now: datetime) -> None:
        with pytest.raises(TaskParseError):
            parse_task_text("   ", now=now)

    def test_title_is_stripped_and_deduped(self, now: datetime) -> None:
        parsed = parse_task_text("  fix   the  bug  ", now=now)
        assert parsed.title == "fix the bug"

    def test_reminder_same_day_at_due(self, now: datetime) -> None:
        parsed = parse_task_text("submit report by Friday", now=now)
        assert parsed.reminder_at == parsed.due_date


class TestParsedTaskModel:
    def test_frozen_dataclass(self) -> None:
        parsed = ParsedTask(title="x")
        with pytest.raises(Exception):  # noqa: B017 - FrozenInstanceError
            parsed.title = "y"  # type: ignore[misc]
