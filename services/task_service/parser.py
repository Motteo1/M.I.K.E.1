"""Natural-language task parsing (§2.11 / §5: "Mike extracts priority/due date").

Deterministic rule-based extraction of due dates, priorities, tags, and
project markers from free-form task text.  An LLM backend (P3) can sit in
front of the same ``ParsedTask`` contract; the rule engine is the offline
fallback and the test oracle.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

__all__ = ["ParsedTask", "TaskParseError", "parse_task_text"]


class TaskParseError(ValueError):
    """Input text could not be parsed into a task."""


@dataclass(frozen=True, slots=True)
class ParsedTask:
    """Output contract shared by the rule parser and any LLM backend."""

    title: str
    due_date: datetime | None = None
    reminder_at: datetime | None = None
    priority: int = 2  # 1=Low 2=Med 3=High 4=Critical (§2.11)
    tags: list[str] = field(default_factory=list)
    project: str | None = None
    source: str = "llm"


_WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

_PRIORITY_WORDS: dict[str, int] = {
    "low": 1,
    "medium": 2,
    "med": 2,
    "normal": 2,
    "high": 3,
    "critical": 4,
    "urgent": 4,
}

_PRIORITY_TOKEN = re.compile(
    r"(?:\b(?P<word>low|medium|med|normal|high|critical|urgent)\s+priority\b"
    r"|\bpriority[:\s]+(?P<word2>low|medium|med|normal|high|critical|urgent)\b"
    r"|\bp(?P<num>[1-4])\b"
    r"|^\s*(?P<crit2>critical|urgent)\s*[:\-—]\s*)",
    re.IGNORECASE,
)

_TAG_TOKEN = re.compile(r"#(?P<tag>[A-Za-z0-9_-]+)")
_PROJECT_TOKEN = re.compile(r"^\s*\[(?P<project>[A-Za-z0-9_-]{1,128})\]\s*")
_ISO_DATE_TOKEN = re.compile(r"\b(?P<iso>\d{4}-\d{2}-\d{2})\b")
_IN_N_DAYS_TOKEN = re.compile(r"\bin\s+(?P<n>\d{1,3})\s+days?\b", re.IGNORECASE)
_STRIP_LEADING = re.compile(
    r"^\s*(?:add(?:\s+a)?\s+task\s*[:\-—]?\s*|remind\s+me\s+to\s+|todo\s*[:\-—]?\s*)",
    re.IGNORECASE,
)


def _end_of_day(base: datetime) -> datetime:
    """17:00 business-hours default for relative due dates."""
    return base.replace(hour=17, minute=0, second=0, microsecond=0)


def _next_weekday(from_date: datetime, weekday: int) -> datetime:
    """The next occurrence of ``weekday`` strictly after ``from_date``'s date."""
    days_ahead = (weekday - from_date.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (from_date + timedelta(days=days_ahead)).replace(
        hour=17, minute=0, second=0, microsecond=0
    )


def _extract_priority(text: str) -> tuple[int, str]:
    match = _PRIORITY_TOKEN.search(text)
    if not match:
        return 2, text
    cleaned = text.replace(match.group(0), " ", 1)
    if match.group("num"):
        return int(match.group("num")), cleaned
    word = match.group("word") or match.group("word2") or match.group("crit2") or ""
    lowered = word.lower()
    if lowered in {"critical", "urgent"} and match.group("crit2"):
        return 4, cleaned
    return _PRIORITY_WORDS.get(lowered, 2), cleaned


def _extract_due_date(text: str, now: datetime) -> tuple[datetime | None, str]:
    """Return (due_date, cleaned_text).  Past references are ignored."""
    lowered = text.lower()

    iso = _ISO_DATE_TOKEN.search(text)
    in_days = _IN_N_DAYS_TOKEN.search(text)

    if in_days:
        n = int(in_days.group("n"))
        due = _end_of_day(now + timedelta(days=n))
        return due, text.replace(in_days.group(0), " ", 1)

    if iso:
        parsed_iso: datetime | None
        try:
            parsed_iso = datetime.fromisoformat(iso.group("iso")).replace(tzinfo=UTC, hour=17)
        except ValueError:
            parsed_iso = None
        if parsed_iso is not None and parsed_iso.date() >= now.date():
            return parsed_iso, text.replace(iso.group(0), " ", 1)
        return None, text

    for phrase, delta in (
        ("tomorrow", 1),
        ("next week", 7),
    ):
        idx = lowered.find(phrase)
        if idx != -1:
            due = _end_of_day(now + timedelta(days=delta))
            cleaned = text[:idx] + text[idx + len(phrase):]
            return due, cleaned

    for name, weekday in _WEEKDAYS.items():
        idx = lowered.find(name)
        if idx != -1 and (idx == 0 or not lowered[idx - 1].isalpha()):
            end = idx + len(name)
            if end < len(lowered) and lowered[end].isalpha():
                continue
            due = _next_weekday(now, weekday)
            cleaned = text[:idx] + text[end:]
            return due, cleaned

    return None, text


def parse_task_text(
    text: str,
    *,
    now: datetime,
    source: str = "llm",
) -> ParsedTask:
    """Parse free-form text into a :class:`ParsedTask`."""
    if not text or not text.strip():
        raise TaskParseError("Task text is empty.")

    working = text
    project: str | None = None
    project_match = _PROJECT_TOKEN.match(working)
    if project_match:
        project = project_match.group("project")
        working = working[project_match.end():]

    tags = [m.group("tag") for m in _TAG_TOKEN.finditer(working)]

    priority, working = _extract_priority(working)
    due_date, working = _extract_due_date(working, now)

    title = _STRIP_LEADING.sub("", working)
    # Drop dangling connectives left behind by phrase removal ("by Friday" →
    # "... by") and collapse whitespace.
    title = re.sub(r"\b(by|before|due|on|at|until)\s*$", "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s+", " ", title).strip(" \t-—:,")

    if not title:
        raise TaskParseError(f"Could not extract a title from: {text!r}")

    return ParsedTask(
        title=title,
        due_date=due_date,
        reminder_at=due_date,
        priority=priority,
        tags=tags,
        project=project,
        source=source,
    )
