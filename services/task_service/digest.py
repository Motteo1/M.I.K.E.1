"""n8n daily digest + reminder window queries (task-board P2-T13).

The digest bundles what n8n's daily cron needs: tasks due today, overdue
tasks, completed-yesterday count, and a deterministic rendered summary
that downstream email/Telegram transports can send verbatim.

P6-T08 Phase B adds the schedule-manager connection: a ``conflict_digest``
summary string (counted/hard/soft) that n8n's daily cron can append to any
delivery, built from the schedule manager's conflict report.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from services.task_service.service import Task, TaskService

__all__ = ["ConflictDigestInfo", "Digest", "DigestBuilder"]


def _start_of_day(day: datetime) -> datetime:
    return datetime.combine(day.date(), time.min, tzinfo=day.tzinfo or UTC)


def _end_of_day(day: datetime) -> datetime:
    return datetime.combine(day.date(), time(23, 59, 59, 999999), tzinfo=day.tzinfo or UTC)


@dataclass(frozen=True, slots=True)
class Digest:
    """Immutable daily digest snapshot."""

    user_id: object  # uuid.UUID
    now: datetime
    due_today: list[Task] = field(default_factory=list)
    overdue: list[Task] = field(default_factory=list)
    completed_yesterday: int = 0

    def render(self) -> str:
        lines: list[str] = ["📋 Task digest"]
        if not self.due_today and not self.overdue:
            lines.append("No tasks due today. 🎉")
        if self.overdue:
            lines.append("")
            lines.append("⚠️ Overdue:")
            for t in self.overdue:
                lines.append(f"  • [{t.priority}] {t.title}")
        if self.due_today:
            lines.append("")
            lines.append("📅 Due today:")
            for t in self.due_today:
                lines.append(f"  • [{t.priority}] {t.title}")
        if self.completed_yesterday:
            lines.append("")
            lines.append(f"✅ Completed yesterday: {self.completed_yesterday}")
        return "\n".join(lines)


class ConflictDigestInfo:
    """Standalone renderer for the schedule-manager conflict line (P6-T08).

    Kept separate from :class:`DigestBuilder` so the calendar service can
    build the line without importing the whole task domain (offline drill
    keeps the core-4 dependencies flat).
    """

    @staticmethod
    def render(hard: int, soft: int, tier2: int) -> str:
        if hard + soft == 0:
            return "No schedule conflicts."
        parts = [f"Schedule conflicts: {hard + soft} ({hard} hard, {soft} soft)"]
        if tier2:
            parts.append(f"  {tier2} require standard approval (synced)")
        return "\n".join(parts)


class DigestBuilder:
    """Builds :class:`Digest` snapshots from a :class:`TaskService`."""

    def __init__(self, svc: TaskService) -> None:
        self._svc = svc

    def build(self, *, user_id: object, now: datetime) -> Digest:
        today_start = _start_of_day(now)
        today_end = _end_of_day(now)
        yesterday_start = today_start - __import__("datetime").timedelta(days=1)

        tasks = [
            t
            for t in self._svc.list_tasks_for_user(user_id)  # type: ignore[arg-type]
            if t.status not in {"done", "cancelled"}
        ]

        overdue = sorted(
            (t for t in tasks if t.due_date is not None and t.due_date < today_start),
            key=lambda t: t.due_date,  # type: ignore[arg-type,return-value]
        )
        due_today = sorted(
            (
                t
                for t in tasks
                if t.due_date is not None and today_start <= t.due_date <= today_end
            ),
            key=lambda t: t.due_date,  # type: ignore[arg-type,return-value]
        )

        completed_yesterday = 0
        for t in self._svc.list_tasks_for_user(user_id):  # type: ignore[arg-type]
            if (
                t.completed_at is not None
                and yesterday_start <= t.completed_at < today_start
            ):
                completed_yesterday += 1

        return Digest(
            user_id=user_id,
            now=now,
            due_today=due_today,
            overdue=overdue,
            completed_yesterday=completed_yesterday,
        )

    def reminders_between(
        self,
        *,
        user_id: object,
        start: datetime,
        end: datetime,
    ) -> list[Task]:
        """Open tasks whose ``reminder_at`` falls inside [start, end]."""
        out = [
            t
            for t in self._svc.list_tasks_for_user(user_id)  # type: ignore[arg-type]
            if t.status not in {"done", "cancelled"}
            and t.reminder_at is not None
            and start <= t.reminder_at <= end
        ]
        return sorted(out, key=lambda t: t.reminder_at)  # type: ignore[arg-type,return-value]

    def conflict_digest(self, *, conflicts: list[Any] | None = None) -> str:
        """Schedule-manager conflicts section (P6-T08 Phase B).

        ``conflicts`` comes from the calendar service's resolver report
        (``ScheduleResolver.evaluate(...).conflicts``). The renderer is
        deterministic (snapshot-friendly like the task sections). If
        ``conflicts`` is None (schedule data not fetched by the caller),
        a quiet skip means the digest degrades gracefully for task-only
        installs.
        """
        if conflicts is None:
            return ""
        if not conflicts:
            return "No schedule conflicts."
        hard = sum(1 for c in conflicts if getattr(c.severity, "value", c.severity) == "hard")
        soft = len(conflicts) - hard
        tier2 = sum(1 for c in conflicts if getattr(c, "tier_required", 1) >= 2)
        lines = [f"Schedule conflicts: {len(conflicts)} ({hard} hard, {soft} soft)"]
        if tier2:
            lines.append(f"  {tier2} require standard approval (synced)")
        return "\n".join(lines)
