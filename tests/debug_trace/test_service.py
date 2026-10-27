"""Debug/Trace Service tests (P2-T19): ingest, query, propagation, log-level gate.

Specs: ARCHITECTURE.md §2.17 (trace_log), §3.17 (TraceQuery + endpoints),
Enhancement 11 (OTel middleware, structlog JSON, Tier-3 log-level gate),
§4.7 (immutable audit_log — log-level changes are audit-logged).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections.abc import Iterator  # noqa: TC003 - pytest fixture annotation
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI  # noqa: TC002 - pytest fixture annotation
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session  # noqa: TC002 - pytest fixture annotation

from mike_common.db import Base
from mike_common.db.models.audit import AuditLog
from mike_common.db.models.trace import TraceLog

# ── Helpers ───────────────────────────────────────────────────────────────────


def _trace_kwargs(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "request_id": uuid.uuid4(),
        "span_id": uuid.uuid4(),
        "parent_span_id": None,
        "service_name": "task-service",
        "operation": "task.create",
        "level": "info",
        "message": "task created",
        "attributes": {"task_id": "t-1"},
    }
    base.update(overrides)
    return base


def _insert_approved_approval(
    dbsession: Session, token: str
) -> uuid.UUID:
    """Insert an approved Tier-3 approval row with a one-time token (§4.6 shape)."""
    requester = uuid.uuid4()
    dbsession.execute(
        Base.metadata.tables["user"].insert().values(
            id=requester,
            username=f"req-{secrets.token_hex(4)}",
            password_hash="x",
            totp_enabled=False,
            role="admin",
        )
    )
    approval_id = uuid.uuid4()
    now = datetime.now(UTC)
    dbsession.execute(
        Base.metadata.tables["approval_request"].insert().values(
            id=approval_id,
            requester=requester,
            actor_service="debug-trace-test",
            action_type="log_level_change",
            summary="flip log level to DEBUG",
            diff="{}",
            risk_level="high",
            risk_score=0.9,
            urgency_score=0.2,
            scope_score=0.3,
            tier=3,
            tier_reasoning="unit test",
            context_profile="default_generic",
            expires_at=now + timedelta(hours=1),
            mfa_required=False,
            status="approved",
            approval_token_hash=hashlib.sha256(token.encode()).hexdigest(),
            created_at=now,
        )
    )
    dbsession.commit()
    return approval_id


class TestIngest:
    def test_ingest_persists_span(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService

        svc = TraceIngestService()
        kwargs = _trace_kwargs()
        rec = svc.ingest(dbsession, **kwargs)

        row = dbsession.get(TraceLog, rec.id)
        assert row is not None
        assert str(row.request_id) == str(kwargs["request_id"])
        assert row.service_name == "task-service"
        assert row.operation == "task.create"
        assert row.level == "info"
        assert row.attributes == {"task_id": "t-1"}
        assert row.stack_trace is None
        assert row.start_time is not None  # defaulted to now

    def test_ingest_level_validated(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceValidationError

        with pytest.raises(TraceValidationError, match="level"):
            TraceIngestService().ingest(dbsession, **_trace_kwargs(level="verbose"))

    def test_ingest_rejects_empty_service_or_operation(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceValidationError

        with pytest.raises(TraceValidationError, match="service_name"):
            TraceIngestService().ingest(dbsession, **_trace_kwargs(service_name=""))
        with pytest.raises(TraceValidationError, match="operation"):
            TraceIngestService().ingest(dbsession, **_trace_kwargs(operation=""))

    def test_ingest_error_carries_stack_trace(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService

        rec = TraceIngestService().ingest(
            dbsession,
            **_trace_kwargs(level="error", message="boom", stack_trace="Traceback ..."),
        )
        assert rec.stack_trace == "Traceback ..."

    def test_ingest_error_without_stack_trace_ok(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService

        rec = TraceIngestService().ingest(dbsession, **_trace_kwargs(level="error"))
        assert rec.stack_trace is None

    def test_ingest_non_error_with_stack_trace_rejected(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceValidationError

        with pytest.raises(TraceValidationError, match="stack_trace"):
            TraceIngestService().ingest(
                dbsession, **_trace_kwargs(level="info", stack_trace="tb")
            )

    def test_ingest_service_name_length_capped(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceValidationError

        with pytest.raises(TraceValidationError, match="service_name"):
            TraceIngestService().ingest(dbsession, **_trace_kwargs(service_name="x" * 65))

    def test_ingest_rejects_non_positive_duration(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceValidationError

        with pytest.raises(TraceValidationError, match="duration"):
            TraceIngestService().ingest(dbsession, **_trace_kwargs(duration_ms=-1))


class TestQuery:
    @pytest.fixture()
    def seeded(self, dbsession: Session) -> dict[str, Any]:
        from services.debug_trace.service import TraceIngestService

        svc = TraceIngestService()
        ids = {"req": uuid.uuid4(), "other": uuid.uuid4()}
        svc.ingest(dbsession, **_trace_kwargs(request_id=ids["req"], level="debug", operation="a"))
        svc.ingest(dbsession, **_trace_kwargs(request_id=ids["req"], level="info", operation="b"))
        svc.ingest(dbsession, **_trace_kwargs(request_id=ids["req"], level="warn", operation="c"))
        svc.ingest(dbsession, **_trace_kwargs(request_id=ids["req"], level="error", operation="d"))
        svc.ingest(
            dbsession, **_trace_kwargs(request_id=ids["other"], service_name="kb-service", operation="e")
        )
        return {"svc": svc, "ids": ids}

    def test_query_by_request_id(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService

        rows = TraceQueryService().query(
            dbsession, request_id=seeded["ids"]["req"], min_level="debug"
        )
        assert len(rows) == 4
        assert all(r.request_id == seeded["ids"]["req"] for r in rows)

    def test_query_min_level_filters(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService

        rows = TraceQueryService().query(dbsession, request_id=seeded["ids"]["req"], min_level="warn")
        assert {r.level for r in rows} == {"warn", "error"}

    def test_query_min_level_aliases(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService

        rows = TraceQueryService().query(dbsession, request_id=seeded["ids"]["req"], min_level="warning")
        assert {r.level for r in rows} == {"warn", "error"}

    def test_query_by_service(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService

        rows = TraceQueryService().query(dbsession, service="kb-service")
        assert len(rows) == 1
        assert rows[0].service_name == "kb-service"

    def test_query_by_operation_substring(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService

        rows = TraceQueryService().query(dbsession, operation="b")
        assert len(rows) == 1 and rows[0].operation == "b"

    def test_query_limit_default_200(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceQueryService

        req = uuid.uuid4()
        svc = TraceIngestService()
        for _ in range(210):
            svc.ingest(dbsession, **_trace_kwargs(request_id=req))
        rows = TraceQueryService().query(dbsession, request_id=req)
        assert len(rows) == 200

    def test_query_limit_clamped(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService, TraceValidationError

        with pytest.raises(TraceValidationError, match="limit"):
            TraceQueryService().query(
                dbsession, request_id=seeded["ids"]["req"], min_level="debug", limit=0
            )
        with pytest.raises(TraceValidationError, match="limit"):
            TraceQueryService().query(
                dbsession, request_id=seeded["ids"]["req"], min_level="debug", limit=1001
            )

    def test_query_unknown_min_level_rejected(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceQueryService, TraceValidationError

        with pytest.raises(TraceValidationError, match="min_level"):
            TraceQueryService().query(dbsession, min_level="fatal")

    def test_query_time_window(self, dbsession: Session, seeded: dict[str, Any]) -> None:
        from services.debug_trace.service import TraceQueryService

        now = datetime.now(UTC)
        rows = TraceQueryService().query(
            dbsession, request_id=seeded["ids"]["req"], from_ts=now + timedelta(hours=1)
        )
        assert rows == []
        rows = TraceQueryService().query(
            dbsession, request_id=seeded["ids"]["req"], to_ts=now - timedelta(hours=1)
        )
        assert rows == []


class TestSpanTree:
    def test_child_links_to_parent(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService, TraceQueryService

        ingest = TraceIngestService()
        parent = ingest.ingest(dbsession, **_trace_kwargs())
        child = ingest.ingest(dbsession, **_trace_kwargs(parent_span_id=parent.span_id))
        assert child.parent_span_id == parent.span_id

        rows = TraceQueryService().query(dbsession)
        by_span = {r.span_id: r for r in rows}
        assert by_span[child.span_id].parent_span_id in by_span


class TestRequestPropagation:
    """Acceptance: request ID propagated across 3 service hops."""

    def test_three_hop_propagation(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceContext, TraceIngestService, TraceQueryService

        ingest = TraceIngestService()
        request_id = uuid.uuid4()
        parent: Any = None
        for hop, service in enumerate(("api-gateway", "task-service", "kb-service"), start=1):
            ctx = TraceContext(
                request_id=request_id, parent_span_id=parent.span_id if parent else None
            )
            parent = ingest.ingest(
                dbsession,
                request_id=ctx.request_id,
                span_id=ctx.span_id,
                parent_span_id=ctx.parent_span_id,
                service_name=service,
                operation=f"hop{hop}",
                level="info",
            )

        rows = TraceQueryService().query(dbsession, request_id=request_id)
        assert len(rows) == 3
        assert rows[0].parent_span_id is None
        assert rows[1].parent_span_id == rows[0].span_id
        assert rows[2].parent_span_id == rows[1].span_id

    def test_context_new_request_root(self) -> None:
        from services.debug_trace.service import TraceContext

        ctx = TraceContext.new()
        assert ctx.parent_span_id is None
        child = TraceContext.new(parent_span_id=ctx.span_id, request_id=ctx.request_id)
        assert child.request_id == ctx.request_id
        assert child.parent_span_id == ctx.span_id
        assert child.span_id != ctx.span_id


# ── Log-level registry (Tier-3 gated, Enhancement 11 / §5) ────────────────────


class TestLogLevelRegistry:
    def test_set_and_get(self, dbsession: Session) -> None:
        from services.debug_trace.service import LogLevelRegistry

        reg = LogLevelRegistry(dbsession)
        assert reg.get("api-gateway") == "INFO"
        reg.set("api-gateway", "DEBUG", changed_by="admin")
        assert reg.get("api-gateway") == "DEBUG"

    def test_invalid_level_rejected(self, dbsession: Session) -> None:
        from services.debug_trace.service import LogLevelRegistry, TraceValidationError

        with pytest.raises(TraceValidationError, match="level"):
            LogLevelRegistry(dbsession).set("api-gateway", "VERBOSE", changed_by="admin")

    def test_unknown_service_rejected(self, dbsession: Session) -> None:
        from services.debug_trace.service import LogLevelRegistry, TraceValidationError

        with pytest.raises(TraceValidationError, match="service"):
            LogLevelRegistry(dbsession).set("nope-service", "DEBUG", changed_by="admin")

    def test_change_requires_actor(self, dbsession: Session) -> None:
        from services.debug_trace.service import LogLevelRegistry, TraceValidationError

        with pytest.raises(TraceValidationError, match="changed_by"):
            LogLevelRegistry(dbsession).set("api-gateway", "DEBUG", changed_by="")

    def test_change_is_audit_logged(self, dbsession: Session) -> None:
        from services.debug_trace.service import LogLevelRegistry

        LogLevelRegistry(dbsession).set("api-gateway", "DEBUG", changed_by="admin-1")
        rows = dbsession.query(AuditLog).filter(AuditLog.action == "debug.log_level_change").all()
        assert len(rows) == 1
        assert rows[0].actor == "admin-1"
        assert rows[0].result == "success"

    def test_tier_floor_is_3(self) -> None:
        from services.debug_trace.service import LOG_LEVEL_TIER_FLOOR

        assert LOG_LEVEL_TIER_FLOOR == 3

    def test_levels_are_canonical_upper(self, dbsession: Session) -> None:
        from services.debug_trace.service import LogLevelRegistry

        reg = LogLevelRegistry(dbsession)
        reg.set("api-gateway", "debug", changed_by="admin")
        assert reg.get("api-gateway") == "DEBUG"

    def test_known_services_listed(self) -> None:
        from services.debug_trace.service import KNOWN_SERVICES

        assert "api-gateway" in KNOWN_SERVICES
        assert "task-service" in KNOWN_SERVICES


# ── structlog JSON logging (Enhancement 11) ──────────────────────────────────


class TestStructlogJson:
    def test_render_json_has_core_fields(self) -> None:
        from services.debug_trace.logging import render_json

        payload = render_json("info", "task.create", service="task-service", request_id="abc", n=1)
        obj = json.loads(payload)
        assert obj["level"] == "info"
        assert obj["event"] == "task.create"
        assert obj["service"] == "task-service"
        assert obj["request_id"] == "abc"
        assert obj["n"] == 1
        assert "timestamp" in obj

    def test_level_filtering(self) -> None:
        from services.debug_trace.logging import level_priority, should_log

        assert level_priority("DEBUG") < level_priority("ERROR")
        assert should_log("DEBUG", threshold="INFO") is False
        assert should_log("ERROR", threshold="INFO") is True
        assert should_log("info", threshold="warning") is False  # stdlib alias accepted

    def test_configure_and_get_logger(self) -> None:
        from services.debug_trace.logging import configure_logging, get_logger

        configure_logging(service_name="task-service", level="INFO")
        log = get_logger()
        assert log is not None


# ── OTel span exporter bridge (Enhancement 11) ───────────────────────────────


class TestOtelBridge:
    def test_otel_span_becomes_trace_row(self, dbsession: Session) -> None:
        pytest.importorskip("opentelemetry.sdk")
        from opentelemetry.sdk.trace import TracerProvider

        from services.debug_trace.otel import DbSpanExporter

        provider = TracerProvider()
        exporter = DbSpanExporter()
        provider.add_span_processor(exporter.processor(dbsession))

        with provider.get_tracer("test").start_as_current_span("task.create") as span:
            span.set_attribute("request_id", str(uuid.uuid4()))

        rows = dbsession.query(TraceLog).all()
        assert len(rows) == 1
        assert rows[0].operation == "task.create"
        # OTel SDK resource default (no Resource override in the test provider);
        # SDK >=1.45 appends the language ("unknown_service:python"), earlier
        # SDKs left service.name unset (exporter default "unknown_service").
        assert rows[0].service_name.startswith("unknown_service")
        assert rows[0].duration_ms is not None

    def test_exporter_empty_batch_success(self, dbsession: Session) -> None:
        pytest.importorskip("opentelemetry.sdk")
        from opentelemetry.sdk.trace.export import SpanExportResult

        from services.debug_trace.otel import DbSpanExporter

        assert DbSpanExporter().export([]) == SpanExportResult.SUCCESS


# ── FastAPI endpoints (§3.17) ────────────────────────────────────────────────


@pytest.fixture()
def app(dbsession: Session) -> FastAPI:
    from services.debug_trace.api import create_app

    return create_app(db_session_factory=lambda: dbsession)


@pytest.fixture()
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


def _open_client(dbsession: Session) -> TestClient:
    """App with auth disabled for endpoint round-trip tests."""
    from services.debug_trace.api import create_app

    return TestClient(create_app(db_session_factory=lambda: dbsession, auth_enabled=False))


class TestEndpoints:
    def test_query_traces_requires_auth(self, client: TestClient) -> None:
        resp = client.post("/api/v1/debug/query-traces", json={})
        assert resp.status_code == 401

    def test_query_traces_roundtrip(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService

        rid = uuid.uuid4()
        TraceIngestService().ingest(dbsession, **_trace_kwargs(request_id=rid, level="info"))

        resp = _open_client(dbsession).post(
            "/api/v1/debug/query-traces", json={"request_id": str(rid)}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["request_id"] == str(rid)

    def test_query_traces_min_level(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService

        rid = uuid.uuid4()
        svc = TraceIngestService()
        svc.ingest(dbsession, **_trace_kwargs(request_id=rid, level="debug"))
        svc.ingest(dbsession, **_trace_kwargs(request_id=rid, level="error"))

        resp = _open_client(dbsession).post(
            "/api/v1/debug/query-traces",
            json={"request_id": str(rid), "min_level": "warn"},
        )
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["level"] == "error"

    def test_health_breakdown(self, dbsession: Session) -> None:
        from services.debug_trace.service import TraceIngestService

        svc = TraceIngestService()
        svc.ingest(dbsession, **_trace_kwargs(service_name="task-service"))
        svc.ingest(dbsession, **_trace_kwargs(service_name="task-service", level="error"))
        svc.ingest(dbsession, **_trace_kwargs(service_name="kb-service"))

        resp = _open_client(dbsession).get("/api/v1/debug/health")
        assert resp.status_code == 200
        services = {s["service_name"]: s for s in resp.json()["services"]}
        assert services["task-service"]["total_spans"] == 2
        assert services["task-service"]["error_count"] == 1
        assert services["task-service"]["health"] in ("healthy", "degraded")

    def test_services_info(self, dbsession: Session) -> None:
        resp = _open_client(dbsession).get("/api/v1/debug/services")
        assert resp.status_code == 200
        body = resp.json()
        assert body["services"]
        svc0 = body["services"][0]
        assert {"service_name", "version", "build_info", "uptime_seconds"} <= set(svc0)

    def test_log_level_change_is_tier3_gated(self, dbsession: Session) -> None:
        resp = _open_client(dbsession).post(
            "/api/v1/debug/log-level",
            params={"service": "api-gateway", "level": "debug"},
        )
        assert resp.status_code == 403
        assert "approval" in resp.json()["detail"].lower()

    def test_log_level_change_with_approval_token(self, dbsession: Session) -> None:
        """Full Tier-3 path: approved row + one-time token → level flips + audit row."""
        token = secrets.token_urlsafe(32)
        approval_id = _insert_approved_approval(dbsession, token)

        resp = _open_client(dbsession).post(
            "/api/v1/debug/log-level",
            params={"service": "api-gateway", "level": "debug"},
            headers={"X-Approval-Token": token, "X-Approval-Id": str(approval_id)},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["level"] == "DEBUG"

        audits = dbsession.query(AuditLog).filter(AuditLog.action == "debug.log_level_change").all()
        assert audits, "log-level change must be audit-logged"

    def test_log_level_change_bad_token_403(self, dbsession: Session) -> None:
        token = secrets.token_urlsafe(32)
        approval_id = _insert_approved_approval(dbsession, token)

        resp = _open_client(dbsession).post(
            "/api/v1/debug/log-level",
            params={"service": "api-gateway", "level": "debug"},
            headers={"X-Approval-Token": "wrong-token", "X-Approval-Id": str(approval_id)},
        )
        assert resp.status_code == 403

    def test_log_level_change_unknown_service_403_or_422(self, dbsession: Session) -> None:
        token = secrets.token_urlsafe(32)
        approval_id = _insert_approved_approval(dbsession, token)

        resp = _open_client(dbsession).post(
            "/api/v1/debug/log-level",
            params={"service": "not-a-service", "level": "debug"},
            headers={"X-Approval-Token": token, "X-Approval-Id": str(approval_id)},
        )
        assert resp.status_code in (403, 422)
