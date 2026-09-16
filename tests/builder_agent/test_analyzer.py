"""Tests for the Builder Agent Dimension Analyzer (ARCHITECTURE.md §4.3, §2.8).

The analyzer produces the three dimension scores used by the tiered
approval engine: risk, urgency, and scope.
"""

from __future__ import annotations

import pytest

from services.builder_agent.analyzer import (
    DimensionAnalyzer,
    ScopeBreakdown,
)


@pytest.fixture()
def analyzer() -> DimensionAnalyzer:
    return DimensionAnalyzer()


class TestRiskScore:
    def test_simple_crud_is_low_risk(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            command="Build an expense tracker with categories",
            project_name="expense-tracker",
        )
        assert 0.0 <= result.risk_score < 0.4

    def test_network_keyword_raises_risk(self, analyzer: DimensionAnalyzer) -> None:
        baseline = analyzer.analyze("Build a notes app", "notes")
        risky = analyzer.analyze("Build a notes app that calls external HTTP APIs", "notes")
        assert risky.risk_score > baseline.risk_score

    def test_database_keyword_raises_risk(self, analyzer: DimensionAnalyzer) -> None:
        baseline = analyzer.analyze("Build a notes app", "notes")
        risky = analyzer.analyze("Build a notes app with a Postgres database", "notes")
        assert risky.risk_score > baseline.risk_score

    def test_destructive_keywords_raise_risk(self, analyzer: DimensionAnalyzer) -> None:
        baseline = analyzer.analyze("Build a blog", "blog")
        risky = analyzer.analyze("Build a tool that deletes files and overwrites configs", "blog")
        assert risky.risk_score > baseline.risk_score

    def test_secrets_pattern_flags_hard(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            "Build a scraper that posts my api_key and secret token to a webhook",
            "scraper",
        )
        assert result.risk_score >= 0.8
        assert result.needs_manual_review is True

    def test_score_clamped_to_unit_interval(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            "delete overwrite rm -rf secrets api_key database network volume mount exec",
            "chaos",
        )
        assert 0.0 <= result.risk_score <= 1.0


class TestUrgencyScore:
    def test_default_urgency_is_low(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a todo list", "todo")
        assert 0.0 <= result.urgency_score < 0.4

    def test_explicit_urgency_used(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a todo list", "todo", urgency="critical")
        assert result.urgency_score >= 0.9

    def test_urgency_keyword_now(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a report immediately right now urgent", "report")
        assert result.urgency_score > 0.4

    def test_unknown_urgency_label_falls_back(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a widget", "widget", urgency="whenever")
        assert 0.0 <= result.urgency_score <= 1.0


class TestScopeScore:
    def test_simple_project_small_scope(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a counter", "counter")
        assert 0.0 <= result.scope_score < 0.3

    def test_port_mentions_counted(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            "Build a web app exposing ports 8000 and 9000", "webapp"
        )
        breakdown = result.scope_breakdown.to_dict()
        assert breakdown["ports"]
        assert result.scope_score > 0.0

    def test_volume_mentions_counted(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            "Build a service mounting a /data volume", "datasvc"
        )
        breakdown = result.scope_breakdown.to_dict()
        assert breakdown["volumes"]
        assert result.scope_score > 0.0

    def test_network_mentions_counted(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            "Build a proxy on the backend network bridging two hosts", "proxy"
        )
        breakdown = result.scope_breakdown.to_dict()
        assert breakdown["network"]
        assert result.scope_score > 0.0

    def test_scope_breakdown_structure(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a notes app", "notes")
        assert isinstance(result.scope_breakdown, ScopeBreakdown)
        assert set(result.scope_breakdown.to_dict()) == {"ports", "volumes", "network"}

    def test_composite_score_uses_weights(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze(
            "Build an app", "app",
            weights={"risk": 0.85, "urgency": 0.3, "scope": 0.8},
        )
        expected = min(
            0.85 * result.risk_score + 0.3 * result.urgency_score + 0.8 * result.scope_score, 1.0
        )
        assert result.composite_score == pytest.approx(expected)


class TestResult:
    def test_flags_consistent(self, analyzer: DimensionAnalyzer) -> None:
        result = analyzer.analyze("Build a simple calculator", "calc")
        assert result.needs_manual_review is False
        assert result.rationale  # non-empty explanation

    def test_everything_is_deterministic(self, analyzer: DimensionAnalyzer) -> None:
        a = analyzer.analyze("Build a CRM with database and network calls", "crm")
        b = analyzer.analyze("Build a CRM with database and network calls", "crm")
        assert a == b
