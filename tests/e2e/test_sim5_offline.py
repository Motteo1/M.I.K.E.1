"""P3-T07 · E2E Simulation 5: Internet down → chat works → email queues
→ knowledge retrieve → Internet up → flush all (task board P3-T07).

Full-wire offline-degradation scenario over one shared SQLite engine with the
REAL API Gateway (auth + chat + approvals endpoints), the REAL ApprovalEngine
tier floors, the REAL outbox pipeline (probe/flusher with injected fakes), and
a REAL embedded Chroma client for knowledge retrieval:

1. Probe down: ConnectivityProbe reports offline (raw-IP TCP, no DNS).
2. Chat works: POST /api/v1/chat persists the conversation + messages while
   the probe is down — local inference is air-gapped by design (§1.1).
3. Email queues: an approved Tier 1 email draft is enqueued; a probe-gated
   flush defers it (stays pending, zero attempts, no email.send audit).
4. Knowledge retrieve: semantic_search hits the committed KB chunk — the
   retrieval path is local (Chroma + Ollama on knowledge-net), never
   internet-dependent.
5. Internet up: probe reconnects; a flush delivers the queued message;
   email.send=success lands in the immutable audit log (§4.7).

Production gaps closed by this E2E (found red-first):
- Chat endpoint previously returned a stub without persisting the turn —
  conversation memory (Enhancement 3) now writes conversation_message rows
  with offline_mode recorded in injected_context.
- flush_outbox previously audited nothing when the whole batch was deferred;
  a single `email.defer` audit row now covers the offline deferral (§4.7:
  email send outcomes are audited).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from services.outbox_inbox.pipeline import enqueue_email, flush_outbox
from services.testing_framework.mocks import MockSmtpClient
from tests.hermetic_embedding import kb_embedding_function
from tests.integration.conftest import register_and_login

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session


KB_CONTENT = (
    "# Offline Research Digest\n\n"
    "Local-first retrieval keeps the knowledge bank searchable without "
    "internet. The offline digest references household budget reconciliation "
    "and quarterly expense planning."
)


# ── Injected probes (repo convention: no real sockets in tests) ─────────────


class _ScriptedProbe:
    """ConnectivityProbe stand-in whose connectivity flips on demand."""

    def __init__(self, *, online: bool) -> None:
        self.online = online
        self.checks = 0

    def check(self) -> Any:
        from services.outbox_inbox.probe import ProbeResult

        self.checks += 1
        return ProbeResult(connected=self.online)


@pytest.fixture()
def smtp() -> MockSmtpClient:
    return MockSmtpClient()


def _make_flusher(probe: Any, smtp: MockSmtpClient) -> Any:
    from services.outbox_inbox.flusher import SmtpFlusher

    return SmtpFlusher(smtp_client=smtp, probe=probe)


def _kb_collection(tmp_path: Path) -> Any:
    chromadb = pytest.importorskip("chromadb")
    client = chromadb.EphemeralClient()
    return client.get_or_create_collection(
        f"kb-e2e-offline-{uuid.uuid4().hex[:12]}",
        embedding_function=kb_embedding_function(),
    )


def _approval_row(
    db_session: Session,
    *,
    user_id: Any,
    approval_id: uuid.UUID,
    status: str = "pending",
) -> None:
    """Seed an approved-eligible Tier 1 send_email approval request."""
    db_session.execute(
        Base.metadata.tables["approval_request"]
        .insert()
        .values(
            id=approval_id,
            requester=user_id,
            actor_service="api_gateway",
            action_type="send_email_whitelist",
            summary="Offline-draft: weekly budget summary",
            diff='{"to": "alicia@example.com", "subject": "Budget summary"}',
            risk_level="low",
            risk_score=0.2,
            urgency_score=0.4,
            scope_score=0.1,
            tier=1,
            tier_reasoning="e2e sim5 whitelisted send",
            context_profile="email_send_trusted",
            expires_at=datetime.now(UTC) + timedelta(hours=24),
            mfa_required=False,
            status=status,
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()


def _seed_kb_chunk(collection: Any, *, commit_hash: str = "seed") -> str:
    """Index one KB chunk the way finalize_kb_item would (§4.6 step 6f)."""
    item_id = uuid.uuid4()
    collection.upsert(
        ids=[f"{item_id}-chunk-0"],
        documents=[KB_CONTENT],
        metadatas=[
            {
                "item_id": str(item_id),
                "item_hash": "seed-hash",
                "domain_path": "Finance",
                "title": "Offline Research Digest",
                "path": "Finance/offline-research-digest.md",
                "chunk_index": 0,
                "git_commit_hash": commit_hash,
            }
        ],
    )
    return str(item_id)


# ── The E2E scenario ─────────────────────────────────────────────────────────


class TestOfflineDegradationE2E:
    def test_offline_then_reconnect_full_cycle(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        smtp: MockSmtpClient,
        tmp_path: Path,
    ) -> None:
        """Internet down → chat + KB retrieve work → email defers → up → flush."""
        headers = register_and_login(gateway_client)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        offline_probe = _ScriptedProbe(online=False)

        # ── Step 1: probe is DOWN (raw-IP semantics — probe result only).
        from services.outbox_inbox.probe import TcpConnectivityProbe

        dead_probe = TcpConnectivityProbe(connect_fn=lambda h, p, t: False)
        assert dead_probe.check().connected is False
        assert offline_probe.check().connected is False

        # ── Step 2: CHAT WORKS while offline (air-gapped local inference).
        conv_id = str(uuid.uuid4())
        resp = gateway_client.post(
            "/api/v1/chat",
            headers=headers,
            json={
                "message": "Summarize my offline research digest",
                "conversation_id": conv_id,
                "force_offline": True,
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["reply"], "chat must answer while offline"
        assert body["offline_mode"] is True, "offline degradation must be flagged"

        # Conversation memory persisted the turn (Enhancement 3, §2.9).
        convo = db_session.execute(
            Base.metadata.tables["conversation"]
            .select()
            .where(Base.metadata.tables["conversation"].c.id == uuid.UUID(body["conversation_id"]))
        ).fetchone()
        assert convo is not None, "conversation row must be persisted"
        assert convo.message_count == 2  # user turn + assistant turn
        msgs = db_session.execute(
            Base.metadata.tables["conversation_message"]
            .select()
            .where(Base.metadata.tables["conversation_message"].c.conversation_id == convo.id)
        ).fetchall()
        assert [m.role for m in msgs] == ["user", "assistant"]
        assert msgs[1].injected_context is not None
        assert msgs[1].injected_context.get("offline_mode") is True

        # ── Step 3: EMAIL QUEUES — approved draft enqueued, probe-gated
        # flush defers it (stays pending, no attempts, no email.send audit).
        approval_id = uuid.uuid4()
        _approval_row(db_session, user_id=user_row.id, approval_id=approval_id)
        approve = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve", headers=headers, json={}
        )
        assert approve.status_code == 200, approve.text

        message_id = enqueue_email(
            engine,
            user_id=str(user_row.id),
            recipient="alicia@example.com",
            subject="Weekly budget summary",
            body="Queued while the internet was down.",
            approval_id=str(approval_id),
        )
        summary = flush_outbox(engine, flusher=_make_flusher(offline_probe, smtp))
        assert summary["deferred"] == 1
        assert summary["deferred_ids"] == [message_id]
        assert summary["sent"] == 0 and summary["failed"] == 0
        assert len(smtp.sent) == 0, "nothing may reach SMTP while offline"

        outbox = Base.metadata.tables["outbox_message"]
        row = db_session.execute(outbox.select().where(outbox.c.id == uuid.UUID(message_id))).fetchone()
        assert row is not None
        assert row.status == "pending", "offline message must stay pending"
        assert row.attempts == 0, "deferred ≠ failed: no attempts consumed"

        audit_actions = {
            r.action: r.result
            for r in db_session.execute(Base.metadata.tables["audit_log"].select()).fetchall()
        }
        assert "email.send" not in audit_actions, "no send audit while offline"
        assert audit_actions.get("email.defer") == "success", "deferral is audited (§4.7)"

        # ── Step 4: KNOWLEDGE RETRIEVE works while offline (local Chroma).
        collection = _kb_collection(tmp_path)
        _seed_kb_chunk(collection)
        from services.knowledge_bank.finalize import semantic_search

        hits = semantic_search(collection, query="household budget reconciliation", k=3)
        assert hits, "KB retrieval must work offline (knowledge-net is local)"
        top_meta = hits[0]["metadata"]
        assert top_meta.get("domain_path") == "Finance"
        assert top_meta.get("git_commit_hash") == "seed"

        # ── Step 5: INTERNET UP — probe flips, flush delivers the queue.
        online_probe = _ScriptedProbe(online=True)
        assert online_probe.check().connected is True
        summary2 = flush_outbox(engine, flusher=_make_flusher(online_probe, smtp))
        assert summary2["sent"] == 1
        assert summary2["sent_ids"] == [message_id]

        sent_row = db_session.execute(outbox.select().where(outbox.c.id == uuid.UUID(message_id))).fetchone()
        assert sent_row is not None and sent_row.status == "sent"
        assert sent_row.sent_at is not None
        assert sent_row.last_error is None
        assert len(smtp.sent) == 1
        assert smtp.sent[0].recipient == "alicia@example.com"

        # Reconnected outcome audited: defer (earlier) + send success now.
        audit_actions2 = {
            r.action: r.result
            for r in db_session.execute(Base.metadata.tables["audit_log"].select()).fetchall()
        }
        assert audit_actions2.get("email.send") == "success"
        assert audit_actions2.get("email.defer") == "success"
        assert audit_actions2.get("approval.approve") == "success"

    def test_still_offline_keeps_deferring_and_chat_persists(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        smtp: MockSmtpClient,
    ) -> None:
        """Probe stays down across flush cycles: nothing lost, nothing sent."""
        headers = register_and_login(gateway_client)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        offline_probe = _ScriptedProbe(online=False)

        # Chat round-trips (air-gapped) even with the probe down.
        resp = gateway_client.post(
            "/api/v1/chat", headers=headers, json={"message": "hello from offline", "force_offline": True}
        )
        assert resp.status_code == 200
        assert resp.json()["offline_mode"] is True

        approval_id = uuid.uuid4()
        _approval_row(
            db_session, user_id=user_row.id, approval_id=approval_id, status="approved"
        )
        message_id = enqueue_email(
            engine,
            user_id=str(user_row.id),
            recipient="bob@example.com",
            subject="still offline",
            body="two flush cycles, zero sends",
            approval_id=str(approval_id),
        )

        for _ in range(2):
            summary = flush_outbox(engine, flusher=_make_flusher(offline_probe, smtp))
            assert summary["deferred"] == 1
            assert summary["sent"] == 0

        outbox = Base.metadata.tables["outbox_message"]
        row = db_session.execute(outbox.select().where(outbox.c.id == uuid.UUID(message_id))).fetchone()
        assert row is not None
        assert row.status == "pending"
        assert row.attempts == 0, "deferral must never consume retry attempts"
        assert len(smtp.sent) == 0

        # One audit row per flush cycle; still zero email.send rows.
        defer_rows = db_session.execute(
            Base.metadata.tables["audit_log"]
            .select()
            .where(Base.metadata.tables["audit_log"].c.action == "email.defer")
        ).fetchall()
        assert len(defer_rows) == 2
        assert (
            db_session.execute(
                Base.metadata.tables["audit_log"]
                .select()
                .where(Base.metadata.tables["audit_log"].c.action == "email.send")
            ).fetchone()
            is None
        )

    def test_chat_without_offline_flag_not_marked_offline(
        self,
        gateway_client: TestClient,
        db_session: Session,
    ) -> None:
        """Default (online) chat path: persisted turn, offline_mode False."""
        headers = register_and_login(gateway_client)
        resp = gateway_client.post(
            "/api/v1/chat", headers=headers, json={"message": "what's the weather?"}
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["offline_mode"] is False
        assert body["conversation_id"]

        convo = db_session.execute(
            Base.metadata.tables["conversation"]
            .select()
            .where(Base.metadata.tables["conversation"].c.id == uuid.UUID(body["conversation_id"]))
        ).fetchone()
        assert convo is not None
        assert convo.message_count == 2
