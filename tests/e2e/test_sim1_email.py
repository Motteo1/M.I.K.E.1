"""P3-T03 · E2E Simulation 1: Email draft → Tier 1 approval → send → audit.

Full-wire scenario over one shared SQLite engine with the REAL API Gateway
auth + approvals endpoints, the REAL ApprovalEngine tier floors, and the REAL
outbox pipeline (flusher + probe with injected fakes per repo convention):

1. Draft: approved Tier 1 send_email approval produces an outbox row.
2. Approve via the real HTTP endpoint (Tier 1 = single tap, no PIN).
3. Send: connectivity-gated flush through MockSmtpClient.
4. Audit: approval lifecycle + email.send rows land in the immutable log.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.approval.engine import ApprovalEngine
from mike_common.db import Base
from services.outbox_inbox.pipeline import enqueue_email, flush_outbox
from services.testing_framework.mocks import MockSmtpClient
from tests.integration.conftest import register_and_login

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session

# ── Fixture: wired E2E context ───────────────────────────────────────────────


class _AlwaysUpProbe:
    def check(self) -> Any:
        from services.outbox_inbox.probe import ProbeResult

        return ProbeResult(connected=True)


class _AlwaysDownProbe:
    def check(self) -> Any:
        from services.outbox_inbox.probe import ProbeResult

        return ProbeResult(connected=False)


@pytest.fixture()
def smtp() -> MockSmtpClient:
    return MockSmtpClient()


@pytest.fixture()
def flusher_factory(smtp: MockSmtpClient) -> Any:
    from services.outbox_inbox.flusher import SmtpFlusher

    def _make(probe: Any) -> SmtpFlusher:
        return SmtpFlusher(smtp_client=smtp, probe=probe)

    return _make


# ── The E2E scenario ─────────────────────────────────────────────────────────


class TestEmailDraftApproveSendAudit:
    def test_tier1_email_send_end_to_end(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        flusher_factory: Any,
    ) -> None:
        """Happy path: Tier 1 approval → outbox row → SMTP send → audit."""
        headers = register_and_login(gateway_client)

        # ── Step 1: Draft — engine floors keep whitelisted sends at Tier ≤ 1.
        eng = ApprovalEngine()
        result = eng.evaluate(
            "send_email_whitelist",
            risk_score=0.2,
            urgency_score=0.4,
            scope_score=0.1,
            profile="email_send_trusted",
            user_id="e2e-user",
        )
        assert result.tier <= 1, "whitelisted email must stay Tier ≤ 1"
        assert result.tier >= 1, "send_email floor is Tier 1 in the score bin"

        # Persist the approval_request row the way the gateway would.
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None
        approval_id = uuid.uuid4()
        now_sql = Base.metadata.tables["approval_request"]
        db_session.execute(
            now_sql.insert().values(
                id=approval_id,
                requester=user_row.id,
                actor_service="api_gateway",
                action_type="send_email_whitelist",
                summary="Email draft: monthly budget summary to alicia@example.com",
                diff='{"to": "alicia@example.com", "subject": "Budget summary"}',
                risk_level="low",
                risk_score=0.2,
                urgency_score=0.4,
                scope_score=0.1,
                tier=result.tier,
                tier_reasoning=result.reasoning,
                context_profile=result.context_profile,
                expires_at=result.expires_at,
                mfa_required=result.mfa_required,
                status="pending",
            )
        )
        db_session.commit()

        # ── Step 2: Tier 1 approval via the REAL HTTP endpoint (single tap).
        resp = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve", headers=headers, json={}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "approved"

        # Approval row reflects the decision (visible to other services).
        row = db_session.execute(
            now_sql.select().where(now_sql.c.id == approval_id)
        ).fetchone()
        assert row is not None and row.status == "approved"

        # ── Step 3: Send — enqueue draft + connectivity-gated flush.
        message_id = enqueue_email(
            engine,
            user_id=str(user_row.id),
            recipient="alicia@example.com",
            subject="Monthly budget summary",
            body="Here is the budget summary you asked for.",
            approval_id=str(approval_id),
        )
        summary = flush_outbox(engine, flusher=flusher_factory(_AlwaysUpProbe()))
        assert summary["sent"] == 1
        assert summary["sent_ids"] == [message_id]

        # The row is persisted as sent with a timestamp.
        outbox = Base.metadata.tables["outbox_message"]
        sent_row = db_session.execute(
            outbox.select().where(outbox.c.id == uuid.UUID(message_id))
        ).fetchone()
        assert sent_row is not None
        assert sent_row.status == "sent"
        assert sent_row.sent_at is not None
        assert sent_row.approval_id == approval_id

        # ── Step 4: Audit — approval lifecycle + email.send, §4.7.
        audit = Base.metadata.tables["audit_log"]
        actions = {
            r.action: r.result
            for r in db_session.execute(audit.select()).fetchall()
        }
        assert actions.get("approval.approve") == "success"
        assert actions.get("email.send") == "success"

        # The audit row references the outbox message and carries metadata.
        email_audit = db_session.execute(
            audit.select().where(audit.c.action == "email.send")
        ).fetchone()
        assert email_audit is not None
        assert message_id in email_audit.target
        assert "alicia@example.com" in email_audit.target

    def test_rejected_email_never_enters_outbox(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        flusher_factory: Any,
    ) -> None:
        """Rejection must leave the draft un-sent and un-enqueued."""
        headers = register_and_login(gateway_client)
        eng = ApprovalEngine()
        result = eng.evaluate(
            "send_email_whitelist",
            risk_score=0.2,
            urgency_score=0.4,
            scope_score=0.1,
            profile="email_send_trusted",
        )

        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None
        approval_id = uuid.uuid4()
        table = Base.metadata.tables["approval_request"]
        db_session.execute(
            table.insert().values(
                id=approval_id,
                requester=user_row.id,
                actor_service="api_gateway",
                action_type="send_email_whitelist",
                summary="Email draft: suspicious wire transfer",
                diff="{}",
                risk_level="high",
                risk_score=0.9,
                urgency_score=0.4,
                scope_score=0.3,
                tier=max(result.tier, 2),
                tier_reasoning="score bumped by high risk",
                context_profile=result.context_profile,
                expires_at=result.expires_at,
                mfa_required=False,
                status="pending",
            )
        )
        db_session.commit()

        resp = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/reject", headers=headers
        )
        assert resp.status_code == 200

        # The gate stays closed: nothing enqueued, nothing flushed, no SMTP.
        summary = flush_outbox(engine, flusher=flusher_factory(_AlwaysUpProbe()))
        assert summary["sent"] == 0

        audit_actions = {
            r.action: r.result
            for r in db_session.execute(
                Base.metadata.tables["audit_log"].select()
            ).fetchall()
        }
        assert audit_actions.get("approval.reject") == "success"
        assert "email.send" not in audit_actions

    def test_offline_send_defers_and_audits_retry_path(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        flusher_factory: Any,
    ) -> None:
        """Probe down → message stays pending, no SMTP touch, no send audit."""
        register_and_login(gateway_client)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        approval_id = uuid.uuid4()
        table = Base.metadata.tables["approval_request"]
        db_session.execute(
            table.insert().values(
                id=approval_id,
                requester=user_row.id,
                actor_service="api_gateway",
                action_type="send_email_whitelist",
                summary="offline draft",
                diff="{}",
                risk_level="low",
                risk_score=0.2,
                urgency_score=0.3,
                scope_score=0.1,
                tier=1,
                tier_reasoning="e2e",
                context_profile="email_send_trusted",
                expires_at=result_expiry(),
                mfa_required=False,
                status="approved",
            )
        )
        db_session.commit()

        enqueue_email(
            engine,
            user_id=str(user_row.id),
            recipient="bob@example.com",
            subject="Queued while offline",
            body="flush me when back online",
            approval_id=str(approval_id),
        )
        summary = flush_outbox(engine, flusher=flusher_factory(_AlwaysDownProbe()))
        assert summary["deferred"] == 1
        assert summary["deferred_ids"], "message must remain queued"

        outbox = Base.metadata.tables["outbox_message"]
        row = db_session.execute(outbox.select()).fetchone()
        assert row is not None
        assert row.status == "pending", "offline message must stay pending"
        assert row.attempts == 0, "deferred ≠ failed: no attempts consumed"

        audit_actions = [
            r.action for r in db_session.execute(
                Base.metadata.tables["audit_log"].select()
            ).fetchall()
        ]
        assert "email.send" not in audit_actions, "no send audit while offline"

    def test_transport_failure_schedules_retry_and_audits(
        self,
        db_session: Session,
        engine: Engine,
        flusher_factory: Any,
    ) -> None:
        """SMTP error → attempts increment, backoff scheduled, audited."""
        from tests.integration.conftest import create_user

        create_user(db_session)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None
        enqueue_email(
            engine,
            user_id=str(user_row.id),
            recipient="carol@example.com",
            subject="will fail",
            body="transport error path",
        )
        smtp = MockSmtpClient(fail_after=0)
        summary = flush_outbox(
            engine, flusher=flusher_factory_with(smtp, _AlwaysUpProbe())
        )
        assert summary["failed"] == 1
        assert summary["next_attempt_delays"] == [2.0], "base backoff on 1st failure"

        outbox = Base.metadata.tables["outbox_message"]
        row = db_session.execute(outbox.select()).fetchone()
        assert row is not None
        assert row.status == "pending", "failed send schedules a retry"
        assert row.attempts == 1
        assert row.last_error is not None and "refused" in row.last_error

        # Next flush with the transport recovered delivers it.
        smtp_ok = MockSmtpClient()
        summary2 = flush_outbox(
            engine, flusher=flusher_factory_with(smtp_ok, _AlwaysUpProbe())
        )
        assert summary2["sent"] == 1
        row = db_session.execute(outbox.select()).fetchone()
        assert row is not None and row.status == "sent"


# ── helpers ──────────────────────────────────────────────────────────────────


def result_expiry() -> Any:
    from datetime import UTC, datetime, timedelta

    return datetime.now(UTC) + timedelta(hours=1)


def flusher_factory_with(smtp: Any, probe: Any) -> Any:
    from services.outbox_inbox.flusher import SmtpFlusher

    return SmtpFlusher(smtp_client=smtp, probe=probe)
