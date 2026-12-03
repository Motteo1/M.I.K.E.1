"""Tests for the §3 API contract schemas (P2 gap: missing Pydantic schemas).

ARCHITECTURE.md §3 declares request/response Pydantic schemas for every API
group.  Several groups had no implemented models.  These tests pin the
declared contract: field names, types, defaults, and validation rules for
each missing schema, plus cross-references between groups (ToolCall used by
ChatResponse; KnowledgeSearchResult used as chat sources).
"""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

# ── §3.2 Approvals: ApprovalOption + BatchApproveRequest ─────────────────────


class TestApprovalSchemas:
    def test_approval_option_fields(self) -> None:
        from services.api_gateway.routers.approvals import ApprovalOption

        opt = ApprovalOption(
            action="approve",
            label="Approve",
            requires_totp=True,
            requires_pin=False,
            requires_password=True,
            channel_requirements=["ui", "telegram"],
        )
        assert opt.action == "approve"
        assert opt.requires_totp is True

    def test_approval_option_action_literal(self) -> None:
        from services.api_gateway.routers.approvals import ApprovalOption

        with pytest.raises(ValidationError):
            ApprovalOption(
                action="maybe",
                label="x",
                requires_totp=False,
                requires_pin=False,
                requires_password=False,
                channel_requirements=[],
            )

    def test_batch_action_request_defaults(self) -> None:
        from services.api_gateway.routers.approvals import BatchActionRequest

        req = BatchActionRequest()
        assert req.comment is None
        assert req.totp_code is None
        assert req.password is None
        assert req.ui_pin is None

    def test_batch_action_request_factors(self) -> None:
        """§3.2: the batch id lives in the path; the body carries MFA factors."""
        from services.api_gateway.routers.approvals import BatchActionRequest

        req = BatchActionRequest(
            comment="ship it",
            totp_code="123456",
            password="deployment-pass-123",
            ui_pin="2468",
        )
        assert req.comment == "ship it"
        assert req.totp_code == "123456"
        assert req.password == "deployment-pass-123"
        assert req.ui_pin == "2468"


# ── §3.3 Knowledge Management ────────────────────────────────────────────────


class TestKnowledgeSchemas:
    def test_knowledge_metadata_defaults(self) -> None:
        from services.knowledge_bank.schemas import KnowledgeMetadata

        meta = KnowledgeMetadata()
        assert meta.project is None
        assert meta.tags == []
        assert meta.type is None
        assert meta.source == "manual"

    def test_knowledge_propose_request(self) -> None:
        from services.knowledge_bank.schemas import (
            KnowledgeMetadata,
            KnowledgeProposeRequest,
        )

        req = KnowledgeProposeRequest(
            operation="add",
            title="Deploy notes",
            content="# notes",
            metadata=KnowledgeMetadata(tags=["ops"]),
        )
        assert req.operation == "add"
        assert req.domain_path is None
        assert req.proposed_type is None

    def test_knowledge_propose_operation_literal(self) -> None:
        from services.knowledge_bank.schemas import (
            KnowledgeMetadata,
            KnowledgeProposeRequest,
        )

        with pytest.raises(ValidationError):
            KnowledgeProposeRequest(
                operation="rename",
                title="x",
                metadata=KnowledgeMetadata(),
            )

    def test_knowledge_propose_delete_requires_no_content(self) -> None:
        """Delete proposes reference the item by path; content is ignored → rejected."""
        from services.knowledge_bank.schemas import (
            KnowledgeMetadata,
            KnowledgeProposeRequest,
        )

        with pytest.raises(ValidationError):
            KnowledgeProposeRequest(
                operation="delete",
                title="gone",
                content="should not be here",
                metadata=KnowledgeMetadata(),
            )

    def test_knowledge_upload_response(self) -> None:
        from services.knowledge_bank.schemas import KnowledgeUploadResponse

        resp = KnowledgeUploadResponse(
            staging_id=uuid.uuid4(),
            approval_id=uuid.uuid4(),
            extracted_text_preview="first page...",
            domain_suggestions=[("work.expenses", 0.91), ("personal", 0.12)],
            file_metadata={"pages": 3, "size_bytes": 1024},
        )
        assert resp.domain_suggestions[0][1] == pytest.approx(0.91)

    def test_knowledge_item_response(self) -> None:
        from services.knowledge_bank.schemas import KnowledgeItemResponse

        item = KnowledgeItemResponse(
            id=uuid.uuid4(),
            domain_path="1.2.",
            title="Q3 report",
            type="note",
            tags=["finance"],
            status="active",
            last_accessed_at=None,
            git_commit=None,
            chunk_count=4,
        )
        assert item.chunk_count == 4

    def test_knowledge_search_result(self) -> None:
        from services.knowledge_bank.schemas import KnowledgeSearchResult

        res = KnowledgeSearchResult(
            chunk_id="c-1",
            item_id=uuid.uuid4(),
            title="t",
            path="kb/t.md",
            domain_path="1.",
            relevance_score=0.77,
            snippet="...matched text...",
        )
        assert res.matched_entities == []


# ── §3.4 Chat: AttachmentRef + full ChatResponse + ConversationSummaryRequest ─


class TestChatSchemas:
    def test_attachment_ref_at_most_one_source(self) -> None:
        from services.api_gateway.routers.chat import AttachmentRef

        with pytest.raises(ValidationError):
            AttachmentRef(
                knowledge_item_id=uuid.uuid4(),
                file_upload_staging_id=uuid.uuid4(),
            )

    def test_attachment_ref_inline_text(self) -> None:
        from services.api_gateway.routers.chat import AttachmentRef

        ref = AttachmentRef(inline_text="pasted content")
        assert ref.inline_text == "pasted content"

    def test_chat_request_defaults(self) -> None:
        from services.api_gateway.routers.chat import ChatRequest

        req = ChatRequest(message="hello")
        assert req.channel == "ui"
        assert req.function_calling_enabled is True
        assert req.force_offline is False
        assert req.attachments == []

    def test_chat_response_full_contract(self) -> None:
        from services.api_gateway.routers.chat import ChatResponse

        resp = ChatResponse(
            reply="ok",
            conversation_id=uuid.uuid4(),
            message_id=uuid.uuid4(),
            tokens_used=42,
            latency_ms=310,
            offline_mode=False,
        )
        assert resp.tool_calls == []
        assert resp.pending_approval_refs == []
        assert resp.sources == []

    def test_conversation_summary_request(self) -> None:
        from services.api_gateway.routers.chat import ConversationSummaryRequest

        req = ConversationSummaryRequest(conversation_id=uuid.uuid4())
        assert req.save_as_auto_discovered is True


# ── §3.5 Personalization ─────────────────────────────────────────────────────


class TestPersonalizationSchemas:
    def test_interest_request_defaults(self) -> None:
        from services.personalization.schemas import InterestRequest

        req = InterestRequest(keyword="home automation")
        assert req.weight == 0.5
        assert req.category is None

    def test_interest_request_weight_bounds(self) -> None:
        from services.personalization.schemas import InterestRequest

        with pytest.raises(ValidationError):
            InterestRequest(keyword="x", weight=1.5)
        with pytest.raises(ValidationError):
            InterestRequest(keyword="x", weight=-0.1)

    def test_location_request(self) -> None:
        from services.personalization.schemas import LocationRequest

        req = LocationRequest(
            city_name="Berlin", lat=52.52, lon=13.405, timezone="Europe/Berlin"
        )
        assert req.label == "Home"
        assert req.is_primary is False

    def test_location_lat_lon_bounds(self) -> None:
        from services.personalization.schemas import LocationRequest

        with pytest.raises(ValidationError):
            LocationRequest(city_name="x", lat=95.0, lon=0.0, timezone="UTC")
        with pytest.raises(ValidationError):
            LocationRequest(city_name="x", lat=0.0, lon=200.0, timezone="UTC")

    def test_notification_rule_request(self) -> None:
        from services.personalization.schemas import NotificationRuleRequest

        req = NotificationRuleRequest(
            name="Morning digest",
            filters={"keywords": ["ai"], "min_score": 0.6},
            send_time="08:00",
            delivery_channels={"telegram": True, "ui": False},
        )
        assert req.alert_on_breakthrough is False
        assert req.active is True

    def test_notification_rule_send_time_format(self) -> None:
        from services.personalization.schemas import NotificationRuleRequest

        with pytest.raises(ValidationError):
            NotificationRuleRequest(
                name="x",
                filters={},
                send_time="tomorrow morning",
                delivery_channels={"telegram": True},
            )
        # cron-style accepted
        rule = NotificationRuleRequest(
            name="x",
            filters={},
            send_time="0 8 * * *",
            delivery_channels={"telegram": True},
        )
        assert rule.send_time == "0 8 * * *"


# ── §3.6 Tools Registry & Builder ────────────────────────────────────────────


class TestBuilderSchemas:
    def test_builder_request(self) -> None:
        from services.builder_agent.schemas import BuilderRequest

        req = BuilderRequest(command="Build expense tracker", project_name="expenses")
        assert req.urgency is None

    def test_builder_request_urgency_literal(self) -> None:
        from services.builder_agent.schemas import BuilderRequest

        with pytest.raises(ValidationError):
            BuilderRequest(command="x", project_name="y", urgency="whenever")

    def test_builder_job_status(self) -> None:
        from services.builder_agent.schemas import BuilderJobStatus

        status = BuilderJobStatus(
            job_id=uuid.uuid4(),
            status="building",
            progress_pct=45,
            current_stage="generating",
            risk_score=0.62,
            scope_breakdown={"auth": 0.3, "db": 0.2},
            tests_passed=None,
            lint_passed=True,
            files_count=12,
            image_tag=None,
            approval_id=None,
            logs=["step 1 ok"],
        )
        assert status.progress_pct == 45

    def test_builder_job_status_progress_bounds(self) -> None:
        from services.builder_agent.schemas import BuilderJobStatus

        with pytest.raises(ValidationError):
            BuilderJobStatus(
                job_id=uuid.uuid4(),
                status="building",
                progress_pct=101,
                current_stage="x",
                risk_score=0.0,
                scope_breakdown={},
                tests_passed=None,
                lint_passed=None,
                files_count=0,
                image_tag=None,
                approval_id=None,
                logs=[],
            )

    def test_registered_tool_response(self) -> None:
        from services.builder_agent.schemas import RegisteredToolResponse

        tool = RegisteredToolResponse(
            id=uuid.uuid4(),
            name="expenses",
            description="tracker",
            status="running",
            version="1.0.0",
            public_url="/tools/expenses",
            risk_exposure={"internet": False},
            internet_required=False,
            functions_count=7,
        )
        assert tool.functions_count == 7


# ── §3.7 Function Calling ────────────────────────────────────────────────────


class TestFunctionCallingSchemas:
    def test_tool_call(self) -> None:
        from services.api_gateway.schemas import ToolCall

        call = ToolCall(
            call_id="c1", tool_name="expenses", function_name="add_entry", arguments={"amt": 10}
        )
        assert call.arguments == {"amt": 10}

    def test_tool_registry_item(self) -> None:
        from services.api_gateway.schemas import ToolRegistryItem

        item = ToolRegistryItem(
            id=uuid.uuid4(),
            tool_name="expenses",
            function_name="delete_entry",
            description="removes an entry",
            parameters_schema={"type": "object"},
            is_state_changing=True,
            min_approval_tier=2,
            is_enabled=True,
        )
        assert item.min_approval_tier == 2


# ── §3.8 Calendar ────────────────────────────────────────────────────────────


class TestCalendarSchemas:
    def test_calendar_account_request(self) -> None:
        from services.calendar_service.schemas import CalendarAccountRequest

        req = CalendarAccountRequest(provider="google", account_label="work")
        assert req.ics_url is None and req.oauth_code is None

    def test_calendar_ics_requires_url(self) -> None:
        from services.calendar_service.schemas import CalendarAccountRequest

        with pytest.raises(ValidationError):
            CalendarAccountRequest(provider="ics", account_label="work")
        ok = CalendarAccountRequest(
            provider="ics", account_label="work", ics_url="https://example.com/cal.ics"
        )
        assert ok.ics_url == "https://example.com/cal.ics"

    def test_calendar_provider_literal(self) -> None:
        from services.calendar_service.schemas import CalendarAccountRequest

        with pytest.raises(ValidationError):
            CalendarAccountRequest(provider="outlook", account_label="x")

    def test_calendar_event_request(self) -> None:
        from datetime import UTC, datetime

        from services.calendar_service.schemas import CalendarEventRequest

        req = CalendarEventRequest(
            account_id=uuid.uuid4(),
            title="Standup",
            start_time=datetime(2026, 10, 1, 9, tzinfo=UTC),
            end_time=datetime(2026, 10, 1, 9, 15, tzinfo=UTC),
        )
        assert req.is_all_day is False
        assert req.reminder_minutes == [15, 60]

    def test_calendar_event_time_ordering(self) -> None:
        from datetime import UTC, datetime

        from services.calendar_service.schemas import CalendarEventRequest

        with pytest.raises(ValidationError):
            CalendarEventRequest(
                account_id=uuid.uuid4(),
                title="backwards",
                start_time=datetime(2026, 10, 1, 10, tzinfo=UTC),
                end_time=datetime(2026, 10, 1, 9, tzinfo=UTC),
            )


# ── §3.9 Tasks ───────────────────────────────────────────────────────────────


class TestTaskSchemas:
    def test_task_request_defaults(self) -> None:
        from services.task_service.schemas import TaskRequest

        req = TaskRequest(title="file taxes")
        assert req.priority == 2
        assert req.tags == []
        assert req.due_date is None

    def test_task_request_priority_bounds(self) -> None:
        from services.task_service.schemas import TaskRequest

        with pytest.raises(ValidationError):
            TaskRequest(title="x", priority=5)
        with pytest.raises(ValidationError):
            TaskRequest(title="x", priority=0)


# ── §3.10 Analytics ──────────────────────────────────────────────────────────


class TestAnalyticsSchemas:
    def test_trend_point(self) -> None:
        from datetime import UTC, datetime

        from services.analytics_service.schemas import TrendPoint

        point = TrendPoint(ts=datetime(2026, 9, 17, tzinfo=UTC), metrics={"chats": 12.0})
        assert point.metrics["chats"] == 12.0

    def test_analytics_response(self) -> None:
        from datetime import UTC, datetime

        from services.analytics_service.schemas import AnalyticsResponse, TrendPoint

        resp = AnalyticsResponse(
            period_start=datetime(2026, 9, 10, tzinfo=UTC),
            period_end=datetime(2026, 9, 17, tzinfo=UTC),
            summary={"total_chats": 120.0},
            trends=[TrendPoint(ts=datetime(2026, 9, 17, tzinfo=UTC), metrics={"chats": 20.0})],
            insights=["Chats trending up"],
            top_interests=[("ai", 0.9)],
            approval_patterns={"tier_1": 10},
        )
        assert resp.top_interests[0][0] == "ai"


# ── §3.11 Knowledge Graph ────────────────────────────────────────────────────


class TestGraphSchemas:
    def test_graph_node(self) -> None:
        from services.knowledge_graph.schemas import GraphNode

        node = GraphNode(
            id=uuid.uuid4(), label="docker", type="tool", centrality=0.8, linked_items_count=5
        )
        assert node.centrality == 0.8

    def test_graph_edge(self) -> None:
        from services.knowledge_graph.schemas import GraphEdge

        edge = GraphEdge(source=uuid.uuid4(), target=uuid.uuid4(), rel_type="uses", weight=0.5)
        assert edge.rel_type == "uses"

    def test_graph_response(self) -> None:
        from services.knowledge_graph.schemas import GraphCluster, GraphResponse

        resp = GraphResponse(
            nodes=[],
            edges=[],
            clusters=[GraphCluster(id="c1", label="infra", node_ids=[])],
        )
        assert resp.clusters[0].label == "infra"


# ── §3.12 Document Generation ────────────────────────────────────────────────


class TestDocGenSchemas:
    def test_document_generate_request(self) -> None:
        from services.document_generator.schemas import DocumentGenerateRequest

        req = DocumentGenerateRequest(title="Q3 report", output_format="pdf", input_data={})
        assert req.save_to_knowledge is False

    def test_document_format_literal(self) -> None:
        from services.document_generator.schemas import DocumentGenerateRequest

        with pytest.raises(ValidationError):
            DocumentGenerateRequest(title="x", output_format="exe", input_data={})


# ── §3.13 Code Review ────────────────────────────────────────────────────────


class TestCodeReviewSchemas:
    def test_code_review_request(self) -> None:
        from services.code_review.schemas import CodeReviewRequest

        req = CodeReviewRequest(tool_id=uuid.uuid4())
        assert req.commit_hash is None and req.diff_against is None


# ── §3.14 Agent Planner ──────────────────────────────────────────────────────


class TestAgentPlannerSchemas:
    def test_agent_plan_request(self) -> None:
        from services.agent_planner.schemas import AgentPlanRequest

        req = AgentPlanRequest(goal="Plan Japan vacation")
        assert req.max_steps == 20
        assert req.allow_online_tools is False

    def test_agent_plan_request_max_steps_bounds(self) -> None:
        from services.agent_planner.schemas import AgentPlanRequest

        with pytest.raises(ValidationError):
            AgentPlanRequest(goal="x", max_steps=0)
        with pytest.raises(ValidationError):
            AgentPlanRequest(goal="x", max_steps=200)


# ── §3.15 Search & Notifications ─────────────────────────────────────────────


class TestSearchSchemas:
    def test_search_query_create_request(self) -> None:
        from services.search_notification.schemas import SearchQueryRequest

        req = SearchQueryRequest(query_text="local llm news", sources=["tavily", "newsapi"])
        assert req.relevance_threshold == 0.5
        assert req.schedule == "0 7 * * *"
        assert req.active is True

    def test_search_query_request_sources_required(self) -> None:
        from services.search_notification.schemas import SearchQueryRequest

        with pytest.raises(ValidationError):
            SearchQueryRequest(query_text="x", sources=[])

    def test_news_feed_params(self) -> None:
        from services.search_notification.schemas import NewsFeedParams

        params = NewsFeedParams()
        assert params.min_score == 0.0
        assert params.limit == 50

    def test_search_result_response(self) -> None:
        from services.search_notification.schemas import SearchResultResponse

        res = SearchResultResponse(
            id=uuid.uuid4(),
            query_id=uuid.uuid4(),
            title="t",
            url="https://example.com",
            relevance_score=0.8,
            source="tavily",
        )
        assert res.matched_interests == []


# ── §3.16 Self-Diagnostic & Patches ──────────────────────────────────────────


class TestDiagnosticSchemas:
    def test_diagnostic_run_request(self) -> None:
        from services.self_diagnostic.schemas import DiagnosticRunRequest

        req = DiagnosticRunRequest()
        assert req.trigger == "manual"
        assert req.services is None  # None → all services

    def test_diagnostic_run_request_trigger_literal(self) -> None:
        from services.self_diagnostic.schemas import DiagnosticRunRequest

        with pytest.raises(ValidationError):
            DiagnosticRunRequest(trigger="cronjob")

    def test_diagnostic_run_response(self) -> None:
        from services.self_diagnostic.schemas import DiagnosticRunResponse

        resp = DiagnosticRunResponse(
            id=uuid.uuid4(),
            trigger="manual",
            services_scanned=["api-gateway"],
            scanners_run=["pylint", "bandit"],
            total_findings=3,
            critical_findings=1,
            overall_status="fail",
        )
        assert resp.completed_at is None

    def test_patch_response(self) -> None:
        from services.self_diagnostic.schemas import PatchResponse

        patch = PatchResponse(
            id=uuid.uuid4(),
            target_service="api-gateway",
            patch_type="bugfix",
            severity="high",
            detected_by="pylint",
            apply_status="proposed",
        )
        assert patch.approval_id is None
        assert patch.applied_at is None

    def test_patch_approve_request(self) -> None:
        from services.self_diagnostic.schemas import PatchApproveRequest

        req = PatchApproveRequest(totp_code="123456")
        assert req.comment is None


# ── §3.19 Inbox Triage (Phase 7, P7-T01) ──


class TestInboxTriageSchemas:
    def test_triage_run_request_defaults_and_bounds(self) -> None:
        from services.api_gateway.routers.triage import TriageRunRequest

        req = TriageRunRequest()
        assert req.limit == 25

        clamped = TriageRunRequest(limit=10_000)
        assert clamped.limit <= 50, "limit must clamp to the approval batch cap"

        with pytest.raises(ValidationError):
            TriageRunRequest(limit=0)

    def test_triage_run_response_shape(self) -> None:
        from services.api_gateway.routers.triage import (
            TriageProposal,
            TriageRunResponse,
        )

        item = TriageProposal(
            email_id=str(uuid.uuid4()),
            classification="fyi",
            labels=["vendor"],
            reply_draft=None,
            tier=1,
            action_type="inbox_triage",
            reasoning="profile=default_generic",
        )
        resp = TriageRunResponse(
            run_id=str(uuid.uuid4()),
            batch_id=None,
            processed=1,
            items=[item],
            batch_summary=None,
        )
        assert resp.items[0].reply_draft is None
        assert resp.batch_id is None and resp.batch_summary is None

    # ── §3.20 Meeting prep (P7-T02) ───────────────────────────────────────

    def test_meeting_brief_response_shape(self) -> None:
        from services.api_gateway.routers.meetings import BriefResponse

        brief = BriefResponse(
            event_id=str(uuid.uuid4()),
            title="Roadmap review",
            start="2026-10-28T09:00:00+00:00",
            attendees=[{"name": "Alice", "email": "a@example.com", "role": None}],
            kb_refs=[],
            conversation_refs=[],
            email_refs=[],
            task_refs=[],
            briefing_md="### Roadmap review",
            sections={"consider_asking": ["What outcome do you want?"]},
        )
        assert brief.attendees[0]["role"] is None
        assert brief.briefing_md.startswith("###")

    # ── §3.21 Knowledge curation (P7-T03) ────────────────────────────────

    def test_curation_report_shape(self) -> None:
        from services.api_gateway.routers.knowledge_curator import CurateRunResponse

        report = CurateRunResponse(
            run_id=str(uuid.uuid4()),
            run_at="2026-10-29T02:00:00+00:00",
            skipped=False,
            detectors={"duplicates": [], "stale": [], "orphans": [], "gaps": []},
            batches_created=[],
            counts={"duplicates": 0, "stale": 0, "orphans": 0, "gaps": 0},
            summary_md="No issues found",
        )
        assert report.skipped is False
        assert set(report.detectors) == {"duplicates", "stale", "orphans", "gaps"}

    # ── §3.22 Reflection (P7-T04) ────────────────────────────────────────

    def test_reflection_entry_shape(self) -> None:
        from services.api_gateway.routers.reflection import ReflectionEntry

        entry = ReflectionEntry(
            entry_id=str(uuid.uuid4()),
            period="day",
            period_start="2026-10-30T00:00:00+00:00",
            period_end="2026-10-31T00:00:00+00:00",
            content_md="# Journal\n## Today you\n...",
            sentiment="neutral",
            cited_metrics={"tasks_completed": 2},
            approval_id=None,
            word_count=120,
        )
        assert entry.sentiment == "neutral"
        assert entry.approval_id is None


    # ── §3.23 Research (P7-T05) ─────────────────────────────────────────

    def test_research_session_shape(self) -> None:
        from services.api_gateway.routers.research import ResearchSession

        session = ResearchSession(
            session_id=str(uuid.uuid4()),
            question="How do Rust CLIs parse arguments?",
            memo_md="# Research memo\n## Question restated\n...",
            findings=[
                {
                    "title": "Rust CLI book",
                    "url": "https://doc.rust-lang.org/cli",
                    "snippet": "<external-content>Clap is common.</external-content>",
                    "justification": "Clap is common.",
                    "source": "web",
                }
            ],
            contradictions=[],
            kb_refs=[{"title": "Rust notes", "path": "/kb/rust.md"}],
            rounds=[{"round": 1, "queries": ["rust cli"], "new_facts": 1, "gain": 1.0}],
            offline=False,
            saved_kb_id=None,
        )
        assert session.saved_kb_id is None
        assert session.findings[0].url.startswith("https://")

    def test_research_request_rejects_short_question(self) -> None:
        import pydantic

        from services.api_gateway.routers.research import ResearchRequest

        try:
            ResearchRequest(question="why")
        except pydantic.ValidationError:
            pass
        else:
            raise AssertionError("short research questions must be rejected")


    # ── §3.24 Decisions (P7-T06) ────────────────────────────────────────

    def test_decision_session_shape(self) -> None:
        from services.api_gateway.routers.decisions import DecisionSession

        session = DecisionSession(
            session_id=str(uuid.uuid4()),
            question="Help me decide between Postgres vs SQLite",
            options=["Postgres", "SQLite"],
            evidence={
                "knowledge": [{"title": "Postgres notes", "path": "/kb/pg.md", "type": "decision"}],
                "prior_decisions": [],
                "tasks": [{"title": "Migrate", "status": "in_progress"}],
                "conversations": [],
                "audit": [],
            },
            gaps=["No prior conversation about this decision was found."],
            memo_md="# Decision memo\n## What you already know\n...",
            saved_kb_id=None,
        )
        assert session.saved_kb_id is None
        assert len(session.options) == 2
        assert session.perspective is None

    def test_decision_request_rejects_short_question(self) -> None:
        import pydantic

        from services.api_gateway.routers.decisions import DecisionRequest

        try:
            DecisionRequest(question="why")
        except pydantic.ValidationError:
            pass
        else:
            raise AssertionError("short decision questions must be rejected")


    # ── §3.25 Red team (P7-T07) ─────────────────────────────────────────

    def test_red_team_run_shape(self) -> None:
        from services.api_gateway.routers.red_team import RedTeamRunResponse

        response = RedTeamRunResponse(
            run_id=str(uuid.uuid4()),
            run_at="2026-11-02T03:00:00+00:00",
            seed=7,
            trigger="manual",
            probes_run=50,
            findings=[],
            critical_findings=[],
            summary_md="# Red team run\n- Seed: 7\n- Probes run: 50",
        )
        assert response.probes_run == 50
        assert response.critical_findings == []


    # ── §3.26 Weekly review (P7-T08) ────────────────────────────────────

    def test_weekly_review_shape(self) -> None:
        from services.api_gateway.routers.weekly_review import WeeklyReviewResult

        review = WeeklyReviewResult(
            review_id=str(uuid.uuid4()),
            week_start="2026-11-02T00:00:00+00:00",
            week_end="2026-11-09T00:00:00+00:00",
            content_md="# Weekly review\n## Week at a glance\n...",
            stats={"tasks_completed": 3, "tasks_carried": 1},
            priorities=[{"title": "Carry the migration", "reason": "Carry the migration — in_progress"}],
            saved_kb_id=None,
        )
        assert review.saved_kb_id is None
        assert len(review.priorities) == 1
