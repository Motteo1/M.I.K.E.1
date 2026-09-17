"""Metric ingestion, trend computation, dashboard rollups, insights, CSV (§2.13/§3.10).

``usage_metric`` semantics: BIGSERIAL PK, UNIQUE(user_id, metric_date,
metric_name, metric_bucket) with upsert-on-conflict.  The service layer is
persistence-agnostic (``MetricRepository`` seam) and the LLM insight
boundary is an injected ``insight_fn`` — insight generation is Tier 0
(read-only) per §5, so failures degrade to empty insights, never errors.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "AnalyticsService",
    "Dashboard",
    "MetricRecord",
    "MetricRepository",
    "MetricValidationError",
    "TrendPoint",
    "UpsertError",
]

VALID_METRIC_NAMES = frozenset(
    {
        "chats",
        "tokens_used",
        "approvals_pending",
        "approvals_approved",
        "kbs_created",
        "emails_drafted",
        "tools_deployed",
        "tasks_created",
        "tasks_completed",
        "calendar_events",
        "search_queries",
        "digests_sent",
        "breakthroughs",
    }
)
VALID_BUCKETS = frozenset({"hourly", "daily", "weekly", "monthly"})

CSV_HEADER = "metric_date,metric_name,metric_bucket,metric_value"


class MetricValidationError(ValueError):
    """A metric payload violates §2.13 constraints."""


class UpsertError(ValueError):
    """The repository rejected the row key."""


@dataclass(slots=True)
class MetricRecord:
    """Mirror of the §2.13 ``usage_metric`` row."""

    id: int
    user_id: uuid.UUID
    metric_date: date
    metric_name: str
    metric_value: float
    metric_bucket: str = "daily"
    metadata: dict[str, object] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, slots=True)
class TrendPoint:
    """§3.10 ``TrendPoint`` — one day's metric values."""

    ts: datetime
    metrics: dict[str, float]


@dataclass(frozen=True, slots=True)
class Dashboard:
    """§3.10 ``AnalyticsResponse`` subset produced by the service."""

    period_start: datetime
    period_end: datetime
    summary: dict[str, float]
    trends: list[TrendPoint]
    insights: list[str]
    top_interests: list[tuple[str, float]]
    approval_patterns: dict[str, float]


class MetricRepository:
    """List-backed store keyed by the §2.13 UNIQUE tuple."""

    def __init__(self) -> None:
        self._rows: dict[tuple[uuid.UUID, date, str, str], MetricRecord] = {}
        self._next_id = 1

    def upsert(
        self,
        *,
        user_id: str | uuid.UUID,
        metric_date: date,
        metric_name: str,
        metric_value: float,
        metric_bucket: str = "daily",
        metadata: dict[str, object] | None = None,
    ) -> MetricRecord:
        try:
            uid = uuid.UUID(str(user_id))
        except (ValueError, AttributeError, TypeError) as exc:
            raise UpsertError(f"invalid user_id: {user_id!r}") from exc
        key = (uid, metric_date, metric_name, metric_bucket)
        record = MetricRecord(
            id=self._next_id,
            user_id=uid,
            metric_date=metric_date,
            metric_name=metric_name,
            metric_value=metric_value,
            metric_bucket=metric_bucket,
            metadata=dict(metadata or {}),
        )
        self._next_id += 1
        self._rows[key] = record
        return record

    def all(self) -> list[MetricRecord]:
        return list(self._rows.values())

    def in_range(
        self,
        *,
        user_id: uuid.UUID,
        start: date,
        end: date,
    ) -> list[MetricRecord]:
        return sorted(
            (
                r
                for r in self._rows.values()
                if r.user_id == user_id and start <= r.metric_date <= end
            ),
            key=lambda r: (r.metric_date, r.metric_name, r.metric_bucket),
        )


class AnalyticsService:
    """Ingest + rollup + trend + insight + CSV over a :class:`MetricRepository`."""

    def __init__(
        self,
        repo: MetricRepository,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.repo = repo
        self._now_fn = now_fn or (lambda: datetime.now(UTC))

    # ── ingestion ────────────────────────────────────────────────────

    def ingest(
        self,
        *,
        user_id: str | uuid.UUID,
        metric_date: date,
        metric_name: str,
        metric_value: float,
        metric_bucket: str = "daily",
        metadata: dict[str, object] | None = None,
    ) -> MetricRecord:
        if metric_name not in VALID_METRIC_NAMES:
            raise MetricValidationError(
                f"metric_name must be one of {sorted(VALID_METRIC_NAMES)}"
            )
        if metric_bucket not in VALID_BUCKETS:
            raise MetricValidationError(
                f"metric_bucket must be one of {sorted(VALID_BUCKETS)}"
            )
        if metric_value < 0:
            raise MetricValidationError("metric_value must be >= 0")
        return self.repo.upsert(
            user_id=user_id,
            metric_date=metric_date,
            metric_name=metric_name,
            metric_value=float(metric_value),
            metric_bucket=metric_bucket,
            metadata=metadata,
        )

    def ingest_bulk(
        self,
        *,
        user_id: str | uuid.UUID,
        rows: list[dict[str, object]],
    ) -> list[MetricRecord]:
        out: list[MetricRecord] = []
        for row in rows:
            out.append(
                self.ingest(
                    user_id=user_id,
                    metric_date=row["metric_date"],  # type: ignore[arg-type]
                    metric_name=str(row["metric_name"]),
                    metric_value=float(row["metric_value"]),  # type: ignore[arg-type]
                    metric_bucket=str(row.get("metric_bucket", "daily")),
                    metadata=row.get("metadata"),  # type: ignore[arg-type]
                )
            )
        return out

    # ── trends ───────────────────────────────────────────────────────

    def trend(
        self,
        *,
        user_id: str | uuid.UUID,
        metric_name: str,
        start: date,
        end: date,
    ) -> list[TrendPoint]:
        uid = uuid.UUID(str(user_id))
        by_day: dict[date, float] = {}
        for row in self.repo.in_range(user_id=uid, start=start, end=end):
            if row.metric_name == metric_name:
                by_day[row.metric_date] = row.metric_value
        points: list[TrendPoint] = []
        cursor = start
        while cursor <= end:
            points.append(
                TrendPoint(
                    ts=datetime(cursor.year, cursor.month, cursor.day, tzinfo=UTC),
                    metrics={metric_name: by_day.get(cursor, 0.0)},
                )
            )
            cursor += timedelta(days=1)
        return points

    # ── dashboard ────────────────────────────────────────────────────

    def dashboard(
        self,
        *,
        user_id: str | uuid.UUID,
        period_days: int,
        insight_fn: Callable[[str], list[str] | None] | None = None,
        rule_insights: bool = False,
    ) -> Dashboard:
        if period_days <= 0:
            raise MetricValidationError("period_days must be >= 1")
        uid = uuid.UUID(str(user_id))
        now = self._now_fn()
        end = now.date()
        start = end - timedelta(days=period_days - 1)

        rows = self.repo.in_range(user_id=uid, start=start, end=end)

        summary: dict[str, float] = {}
        for row in rows:
            summary[row.metric_name] = summary.get(row.metric_name, 0.0) + row.metric_value

        metric_names = sorted({r.metric_name for r in rows})
        trends: list[TrendPoint] = []
        for i in range(period_days):
            day = start + timedelta(days=i)
            day_rows = [r for r in rows if r.metric_date == day]
            metrics = {name: 0.0 for name in metric_names}
            for r in day_rows:
                metrics[r.metric_name] = metrics.get(r.metric_name, 0.0) + r.metric_value
            trends.append(
                TrendPoint(ts=datetime(day.year, day.month, day.day, tzinfo=UTC), metrics=metrics)
            )

        insights = self._generate_insights(
            user_id=uid, start=start, end=end, summary=summary,
            insight_fn=insight_fn, rule_insights=rule_insights,
        )

        top_interests = sorted(
            summary.items(), key=lambda kv: kv[1], reverse=True
        )[:5]

        approval_patterns = {
            "pending_total": summary.get("approvals_pending", 0.0),
            "approved_total": summary.get("approvals_approved", 0.0),
        }

        return Dashboard(
            period_start=datetime(start.year, start.month, start.day, tzinfo=UTC),
            period_end=datetime(end.year, end.month, end.day, tzinfo=UTC),
            summary=summary,
            trends=trends,
            insights=insights,
            top_interests=top_interests,
            approval_patterns=approval_patterns,
        )

    # ── insights ─────────────────────────────────────────────────────

    def _generate_insights(
        self,
        *,
        user_id: uuid.UUID,
        start: date,
        end: date,
        summary: dict[str, float],
        insight_fn: Callable[[str], list[str] | None] | None,
        rule_insights: bool,
    ) -> list[str]:
        if insight_fn is None and not rule_insights:
            return []
        insights: list[str] = []
        if insight_fn is not None:
            prompt = self._insight_prompt(user_id=user_id, start=start, end=end, summary=summary)
            try:
                result = insight_fn(prompt)
            except Exception:
                result = None
            if result:
                insights.extend(result)
        if rule_insights:
            insights.extend(self._rule_insights(summary))
        return insights

    def _insight_prompt(
        self,
        *,
        user_id: uuid.UUID,
        start: date,
        end: date,
        summary: dict[str, float],
    ) -> str:
        _ = user_id
        lines = [f"Summarize usage {start.isoformat()}..{end.isoformat()}:"]
        for name, value in sorted(summary.items()):
            lines.append(f"- {name}: {value}")
        return "\n".join(lines)

    def _rule_insights(self, summary: dict[str, float]) -> list[str]:
        out: list[str] = []
        for name, value in sorted(summary.items()):
            if value > 0:
                out.append(f"{name}: {value:g} events in period")
        if not out:
            out.append("No activity recorded in period")
        return out

    # ── CSV export ───────────────────────────────────────────────────

    def export_csv(
        self,
        *,
        user_id: str | uuid.UUID,
        start: date,
        end: date,
    ) -> str:
        uid = uuid.UUID(str(user_id))
        rows = self.repo.in_range(user_id=uid, start=start, end=end)
        buf = io.StringIO()
        buf.write(CSV_HEADER + "\n")
        writer = csv.writer(buf, lineterminator="\n")
        for r in rows:
            writer.writerow(
                [
                    r.metric_date.isoformat(),
                    r.metric_name,
                    r.metric_bucket,
                    r.metric_value,
                ]
            )
        return buf.getvalue()
