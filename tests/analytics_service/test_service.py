"""Analytics Service tests (P2-T14, ARCHITECTURE.md §2.13, §3.10).

Acceptance: "7d → 30d dashboard rollups work; deterministic test
snapshots".  Storage is a list-backed repository mirroring the §2.13
``usage_metric`` table (UNIQUE(user_id, metric_date, metric_name,
metric_bucket)); the HTTP boundary for LLM insight generation is
injected — tests never call a real model.
"""

from __future__ import annotations

import csv as csv_module
import io
from datetime import UTC, date, datetime
from typing import Any

import pytest

from services.analytics_service.service import (
    AnalyticsService,
    MetricRepository,
    MetricValidationError,
    TrendPoint,
    UpsertError,
)


def _d(day: int) -> date:
    return date(2026, 9, day)


def _ts(day: int, hour: int = 0) -> datetime:
    return datetime(2026, 9, day, hour, tzinfo=UTC)


@pytest.fixture()
def svc() -> AnalyticsService:
    return AnalyticsService(repo=MetricRepository(), now_fn=lambda: _ts(30, 12))


class TestIngestion:
    def test_ingest_single_metric(self, svc: AnalyticsService) -> None:
        row = svc.ingest(
            user_id="11111111-1111-1111-1111-111111111111",
            metric_date=_d(17),
            metric_name="chats",
            metric_value=5.0,
            metric_bucket="daily",
        )
        assert row.metric_value == 5.0
        assert row.metric_bucket == "daily"
        assert row.metadata == {}

    def test_upsert_same_key_updates_value(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(17), metric_name="chats", metric_value=1.0)
        row = svc.ingest(user_id=user, metric_date=_d(17), metric_name="chats", metric_value=3.0)
        assert row.metric_value == 3.0
        assert len(svc.repo.all()) == 1  # UNIQUE key, replaced

    def test_same_key_different_bucket_coexists(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(17), metric_name="chats", metric_value=1.0, metric_bucket="hourly")
        svc.ingest(user_id=user, metric_date=_d(17), metric_name="chats", metric_value=2.0, metric_bucket="daily")
        assert len(svc.repo.all()) == 2

    def test_invalid_metric_name_rejected(self, svc: AnalyticsService) -> None:
        with pytest.raises(MetricValidationError):
            svc.ingest(user_id="11111111-1111-1111-1111-111111111111", metric_date=_d(17), metric_name="bogus", metric_value=1.0)

    def test_invalid_bucket_rejected(self, svc: AnalyticsService) -> None:
        with pytest.raises(MetricValidationError):
            svc.ingest(user_id="11111111-1111-1111-1111-111111111111", metric_date=_d(17), metric_name="chats", metric_value=1.0, metric_bucket="yearly")

    def test_negative_value_rejected(self, svc: AnalyticsService) -> None:
        with pytest.raises(MetricValidationError):
            svc.ingest(user_id="11111111-1111-1111-1111-111111111111", metric_date=_d(17), metric_name="chats", metric_value=-1.0)

    def test_bulk_ingest(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        rows = [
            {"metric_date": _d(17), "metric_name": "chats", "metric_value": 2.0},
            {"metric_date": _d(17), "metric_name": "tokens_used", "metric_value": 100.0},
        ]
        out = svc.ingest_bulk(user_id=user, rows=rows)
        assert len(out) == 2

    def test_metadata_roundtrip(self, svc: AnalyticsService) -> None:
        row = svc.ingest(
            user_id="11111111-1111-1111-1111-111111111111",
            metric_date=_d(17),
            metric_name="chats",
            metric_value=1.0,
            metadata={"channel": "telegram"},
        )
        assert row.metadata == {"channel": "telegram"}


class TestTrends:
    def test_trend_points_ordered_by_date(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(15), metric_name="chats", metric_value=1.0)
        svc.ingest(user_id=user, metric_date=_d(14), metric_name="chats", metric_value=2.0)
        svc.ingest(user_id=user, metric_date=_d(16), metric_name="chats", metric_value=3.0)
        points = svc.trend(user_id=user, metric_name="chats", start=_d(14), end=_d(16))
        assert [p.metrics.get("chats") for p in points] == [2.0, 1.0, 3.0]
        assert all(isinstance(p, TrendPoint) for p in points)

    def test_trend_gaps_filled_with_zero(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(14), metric_name="chats", metric_value=2.0)
        svc.ingest(user_id=user, metric_date=_d(16), metric_name="chats", metric_value=3.0)
        points = svc.trend(user_id=user, metric_name="chats", start=_d(14), end=_d(16))
        assert [p.metrics.get("chats") for p in points] == [2.0, 0.0, 3.0]

    def test_trend_isolates_users(self, svc: AnalyticsService) -> None:
        u1 = "11111111-1111-1111-1111-111111111111"
        u2 = "22222222-2222-2222-2222-222222222222"
        svc.ingest(user_id=u2, metric_date=_d(15), metric_name="chats", metric_value=9.0)
        points = svc.trend(user_id=u1, metric_name="chats", start=_d(15), end=_d(15))
        assert points[0].metrics.get("chats") == 0.0


class TestDashboardRollups:
    def test_seven_day_rollup(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        # 7 windows ending 2026-09-30: 24..30
        svc.ingest(user_id=user, metric_date=_d(28), metric_name="chats", metric_value=4.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=6.0)
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.summary["chats"] == 10.0

    def test_older_data_excluded_from_7d(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(10), metric_name="chats", metric_value=99.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=2.0)
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.summary["chats"] == 2.0

    def test_rollup_7d_to_30d_expands(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(3), metric_name="tasks_created", metric_value=5.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="tasks_created", metric_value=1.0)
        d7 = svc.dashboard(user_id=user, period_days=7)
        d30 = svc.dashboard(user_id=user, period_days=30)
        assert d7.summary["tasks_created"] == 1.0
        assert d30.summary["tasks_created"] == 6.0

    def test_dashboard_trend_points_count(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=1.0)
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert len(dashboard.trends) == 7

    def test_period_end_is_now_date(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.period_end.date() == _d(30)
        assert dashboard.period_start.date() == _d(24)

    def test_metrics_missing_summary_defaults_zero(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.summary == {}


class TestInsights:
    def test_insights_from_llm_backend(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=3.0)
        calls: list[dict[str, Any]] = []

        def fake_llm(prompt: str) -> list[str]:
            calls.append({"prompt": prompt})
            return ["Chat volume is up.", "Consider batching approvals."]

        dashboard = svc.dashboard(user_id=user, period_days=7, insight_fn=fake_llm)
        assert dashboard.insights == ["Chat volume is up.", "Consider batching approvals."]
        assert len(calls) == 1
        assert "chats" in calls[0]["prompt"]

    def test_no_insight_fn_means_empty_insights(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=3.0)
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.insights == []

    def test_insight_fn_failure_degrades_gracefully(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=3.0)

        def broken_llm(prompt: str) -> list[str]:
            raise RuntimeError("ollama down")

        dashboard = svc.dashboard(user_id=user, period_days=7, insight_fn=broken_llm)
        assert dashboard.insights == []

    def test_fallback_rule_insight_on_request(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(28), metric_name="chats", metric_value=2.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=8.0)
        dashboard = svc.dashboard(
            user_id=user, period_days=7, insight_fn=lambda p: None, rule_insights=True
        )
        assert dashboard.insights
        assert any("chats" in i.lower() for i in dashboard.insights)

    def test_approval_patterns_detected(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(28), metric_name="approvals_pending", metric_value=5.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="approvals_approved", metric_value=2.0)
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.approval_patterns["pending_total"] == 5.0
        assert dashboard.approval_patterns["approved_total"] == 2.0

    def test_top_interests_ranked(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="search_queries", metric_value=1.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=9.0)
        dashboard = svc.dashboard(user_id=user, period_days=7)
        assert dashboard.top_interests[0][0] == "chats"


class TestCsvExport:
    def test_csv_columns_and_rows(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(28), metric_name="chats", metric_value=4.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=6.0)
        text = svc.export_csv(user_id=user, start=_d(28), end=_d(29))
        reader = list(csv_module.DictReader(io.StringIO(text)))
        assert reader[0]["metric_name"] == "chats"
        assert {float(r["metric_value"]) for r in reader} == {4.0, 6.0}

    def test_csv_header_stable(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(28), metric_name="chats", metric_value=1.0)
        text = svc.export_csv(user_id=user, start=_d(28), end=_d(28))
        assert text.splitlines()[0] == "metric_date,metric_name,metric_bucket,metric_value"

    def test_csv_excludes_other_users(self, svc: AnalyticsService) -> None:
        u1 = "11111111-1111-1111-1111-111111111111"
        u2 = "22222222-2222-2222-2222-222222222222"
        svc.ingest(user_id=u1, metric_date=_d(28), metric_name="chats", metric_value=1.0)
        svc.ingest(user_id=u2, metric_date=_d(28), metric_name="chats", metric_value=2.0)
        text = svc.export_csv(user_id=u1, start=_d(28), end=_d(28))
        assert "2.0" not in text

    def test_csv_deterministic_snapshot(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        svc.ingest(user_id=user, metric_date=_d(28), metric_name="chats", metric_value=4.0)
        svc.ingest(user_id=user, metric_date=_d(29), metric_name="chats", metric_value=6.0)
        a = svc.export_csv(user_id=user, start=_d(28), end=_d(29))
        b = svc.export_csv(user_id=user, start=_d(28), end=_d(29))
        assert a == b

    def test_csv_empty_range(self, svc: AnalyticsService) -> None:
        user = "11111111-1111-1111-1111-111111111111"
        text = svc.export_csv(user_id=user, start=_d(1), end=_d(2))
        assert text.splitlines() == ["metric_date,metric_name,metric_bucket,metric_value"]


class TestRepoGuard:
    def test_upsert_error_on_bad_key(self) -> None:
        repo = MetricRepository()
        with pytest.raises(UpsertError):
            repo.upsert(
                user_id="not-a-uuid",
                metric_date=_d(17),
                metric_name="chats",
                metric_value=1.0,
                metric_bucket="daily",
            )


class TestPeriodValidation:
    def test_invalid_period_days(self, svc: AnalyticsService) -> None:
        with pytest.raises(MetricValidationError):
            svc.dashboard(user_id="11111111-1111-1111-1111-111111111111", period_days=0)


class TestTrendPointModel:
    def test_trend_point_holds_metrics(self) -> None:
        point = TrendPoint(ts=_ts(15), metrics={"chats": 1.0})
        assert point.metrics == {"chats": 1.0}
