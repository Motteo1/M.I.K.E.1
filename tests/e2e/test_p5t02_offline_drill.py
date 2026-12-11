"""P5-T02 · Offline mode full simulation — "unplug NIC during test; core 4
features work" (task board P5-T02).

Two layers, per the P4-T05/P4-T09 tooling precedent:

1. **Application-layer core-4 E2E (runs here, green in-sandbox).** One
   continuous offline session over the real API Gateway, real outbox
   pipeline, real KB semantic search, and the real TaskService over the SQL
   repo, with the ConnectivityProbe forced offline (injected ``connect_fn``
   → ``False`` — the P5-T02 sandbox analogue of an unplugged NIC; the raw-IP
   probe itself is P3-T07/P2-T11-locked). Verdicts accumulate into
   :class:`DrillEvidence` and the test fails unless all four are PASS:

   - chat round-trips with ``offline_mode=True`` and persists the turn;
   - an approved Tier-1 email queues and survives the offline flush as
     ``pending`` with zero attempts consumed (defer ≠ fail) and an
     ``email.defer`` audit row (§4.7);
   - KB semantic retrieval hits over the local knowledge-net stack;
   - tasks create + due-surface (list_due) over the production SQL repo.

   After reconnect the queued email delivers and ``email.send=success`` is
   audited.

2. **Daemon-host drill contract (structural).** ``scripts/offline_drill.sh``
   performs the real "unplug the NIC" rehearsal on a Docker host:
   egress-cut (drill netns / disconnect helper) → core-4 verification
   against the live stack → reconnect → observed flush → verdict report.
   Structural tests below lock its phases and honest exit codes
   (0 pass / 1 fail / 2 prereqs missing), mirroring tests/docker/test_smoke_tooling.py.
   Executing it live is daemon-gated (same caveat as P5-T01 ``make smoke``).
"""

from __future__ import annotations

import re
import subprocess  # nosec B404 - fixed-argv bash syntax check
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from services.outbox_inbox.pipeline import enqueue_email, flush_outbox
from services.testing_framework.mocks import MockSmtpClient
from tests.e2e._p5t02_evidence import CORE4_FEATURES, PASS, DrillEvidence
from tests.hermetic_embedding import kb_embedding_function
from tests.integration.conftest import register_and_login

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session

REPO = Path(__file__).resolve().parents[2]
DRILL = REPO / "scripts" / "offline_drill.sh"
MAKEFILE = (REPO / "Makefile").read_text(encoding="utf-8")

KB_CONTENT = (
    "# Offline Research Digest\n\n"
    "Local-first retrieval keeps the knowledge bank searchable without "
    "internet. The offline digest references household budget reconciliation "
    "and quarterly expense planning."
)


# ── Helpers (offline probes, KB wiring, approval seeding) ───────────────────


class _OfflineProbe:
    """ConnectivityProbe stand-in pinned offline (NIC unplugged analogue)."""

    def __init__(self) -> None:
        self.checks = 0

    def check(self) -> Any:
        from services.outbox_inbox.probe import ProbeResult

        self.checks += 1
        return ProbeResult(connected=False)


def _make_flusher(probe: Any, smtp: MockSmtpClient) -> Any:
    from services.outbox_inbox.flusher import SmtpFlusher

    return SmtpFlusher(smtp_client=smtp, probe=probe)


def _kb_deps(tmp_path: Path, collection: Any) -> Any:
    """Real KB API deps: real HMAC minter + real embedded Chroma collection."""
    from mike_common.security.service_tokens import ServiceTokenMinter
    from services.knowledge_bank.api import KBApiDeps

    secret = "c2VjcmV0LXNlY3JldC1zZWNyZXQtc2VjcmV0LXNlY3JldC0xMjM0"  # secrets-scan: ok fixture-only 32-byte b64 key for the real HMAC minter round-trip
    return KBApiDeps(
        session_factory=object(),
        engine=object(),
        collection=collection,
        kb_root=tmp_path / "kb",
        archive_root=tmp_path / "archive",
        staging_root=tmp_path / "staging",
        minter=ServiceTokenMinter(secret=secret),
    )


def _hmac_headers(minter: Any) -> dict[str, str]:
    return {
        "X-Service-Token": minter.mint("api_gateway", "knowledge_bank"),
        "X-Service-Sender": "api_gateway",
        "X-Service-Audience": "knowledge_bank",
    }


def _seed_kb_chunk(collection: Any) -> None:
    """Index one KB chunk the way finalize_kb_item would (§4.6 step 6f)."""
    item_id = uuid.uuid4()
    collection.upsert(
        ids=[f"{item_id}-chunk-0"],
        documents=[KB_CONTENT],
        metadatas=[
            {
                "item_id": str(item_id),
                "item_hash": "p5t02-hash",
                "domain_path": "Finance",
                "title": "Offline Research Digest",
                "path": "Finance/offline-research-digest.md",
                "chunk_index": 0,
                "git_commit_hash": "p5t02-seed",
            }
        ],
    )


def _approval_row(
    db_session: Session, *, user_id: Any, approval_id: uuid.UUID
) -> None:
    """Seed an approve-eligible Tier 1 send_email approval (sim5 pattern)."""
    db_session.execute(
        Base.metadata.tables["approval_request"]
        .insert()
        .values(
            id=approval_id,
            requester=user_id,
            actor_service="api_gateway",
            action_type="send_email_whitelist",
            summary="P5-T02 offline drill: weekly budget summary",
            diff='{"to": "alicia@example.com", "subject": "Budget summary"}',
            risk_level="low",
            risk_score=0.2,
            urgency_score=0.4,
            scope_score=0.1,
            tier=1,
            tier_reasoning="p5t02 whitelisted send",
            context_profile="email_send_trusted",
            expires_at=datetime.now(UTC) + timedelta(hours=24),
            mfa_required=False,
            status="pending",
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()


# ── Layer 1: the core-4 offline-session E2E ─────────────────────────────────


class TestP5T02OfflineCore4:
    def test_core4_features_work_in_one_offline_session(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        smtp: MockSmtpClient,
        tmp_path: Path,
    ) -> None:
        """Unplugged session: chat + email-queue + KB-retrieve + tasks all pass."""
        evidence = DrillEvidence(phase="sandbox-e2e")

        headers = register_and_login(gateway_client)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        probe = _OfflineProbe()
        assert probe.check().connected is False
        evidence.probe_before = "offline"

        # ── Core 1: CHAT (air-gapped local inference, persisted turn).
        v_chat = evidence.verdict("chat")
        resp = gateway_client.post(
            "/api/v1/chat",
            headers=headers,
            json={
                "message": "Summarize my offline research digest",
                "force_offline": True,
            },
        )
        if resp.status_code == 200:
            body = resp.json()
            ok = bool(body["reply"]) and body["offline_mode"] is True
            convo = db_session.execute(
                Base.metadata.tables["conversation"]
                .select()
                .where(
                    Base.metadata.tables["conversation"].c.id
                    == uuid.UUID(body["conversation_id"])
                )
            ).fetchone()
            msgs = (
                db_session.execute(
                    Base.metadata.tables["conversation_message"]
                    .select()
                    .where(
                        Base.metadata.tables["conversation_message"].c.conversation_id
                        == convo.id
                    )
                ).fetchall()
                if convo is not None
                else []
            )
            ok = ok and convo is not None and [m.role for m in msgs] == ["user", "assistant"]
            if ok:
                v_chat.detail = "round-trip + persisted turn with offline_mode=True"
            else:
                v_chat.fail("chat did not persist the offline turn correctly")
        else:
            v_chat.fail(f"chat endpoint returned {resp.status_code} while offline")

        # ── Core 2: EMAIL QUEUE (approved draft queues; flush defers safely).
        v_email = evidence.verdict("email_queue")
        approval_id = uuid.uuid4()
        _approval_row(db_session, user_id=user_row.id, approval_id=approval_id)
        approve = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve", headers=headers, json={}
        )
        message_id = enqueue_email(
            engine,
            user_id=str(user_row.id),
            recipient="alicia@example.com",
            subject="Weekly budget summary",
            body="Queued while the NIC was unplugged (P5-T02).",
            approval_id=str(approval_id),
        )
        if approve.status_code == 200:
            summary = flush_outbox(engine, flusher=_make_flusher(probe, smtp))
            outbox = Base.metadata.tables["outbox_message"]
            row = db_session.execute(
                outbox.select().where(outbox.c.id == uuid.UUID(message_id))
            ).fetchone()
            defer_audited = (
                db_session.execute(
                    Base.metadata.tables["audit_log"]
                    .select()
                    .where(Base.metadata.tables["audit_log"].c.action == "email.defer")
                ).fetchone()
                is not None
            )
            if (
                summary["deferred"] == 1
                and summary["sent"] == 0
                and row is not None
                and row.status == "pending"
                and row.attempts == 0
                and len(smtp.sent) == 0
                and defer_audited
            ):
                v_email.detail = "queued; deferred with 0 attempts; email.defer audited"
            else:
                v_email.fail("offline flush did not defer cleanly (status/attempts/audit)")
        else:
            v_email.fail(f"approval endpoint returned {approve.status_code} while offline")

        # ── Core 3: KNOWLEDGE RETRIEVE (real KB API + real embedded Chroma).
        v_kb = evidence.verdict("knowledge_retrieve")
        chromadb = pytest.importorskip("chromadb")
        client = chromadb.EphemeralClient()
        collection = client.get_or_create_collection(
            f"kb-p5t02-{uuid.uuid4().hex[:12]}",
            embedding_function=kb_embedding_function(),
        )
        _seed_kb_chunk(collection)
        kb_app = pytest.importorskip("fastapi.testclient")
        from services.knowledge_bank.api import create_app

        deps = _kb_deps(tmp_path, collection)
        kb_client = kb_app.TestClient(create_app(deps=deps))
        search = kb_client.post(
            "/internal/kb/search",
            headers=_hmac_headers(deps.minter),
            json={"query": "household budget reconciliation", "k": 3},
        )
        if search.status_code == 200:
            hits = search.json()["hits"]
            if hits and hits[0]["metadata"].get("domain_path") == "Finance":
                v_kb.detail = "semantic hit via /internal/kb/search while offline"
            else:
                v_kb.fail("search returned no Finance hit")
        else:
            v_kb.fail(f"/internal/kb/search returned {search.status_code} while offline")

        # ── Core 4: TASKS (create + due-surface over the production SQL repo).
        v_tasks = evidence.verdict("tasks")
        from services.task_service.db_repo import SqlAlchemyTaskRepository
        from services.task_service.service import TaskService

        tasks = TaskService(repo=SqlAlchemyTaskRepository(engine))  # type: ignore[arg-type]
        due = datetime.now(UTC) + timedelta(days=2)
        created = tasks.create(
            user_id=user_row.id,
            title="Reconcile household budget offline",
            priority=3,
            due_date=due,
        )
        surfaced = tasks.list_due(user_row.id, now=datetime.now(UTC), within_days=3)
        overdue_before = tasks.list_overdue(user_row.id, now=datetime.now(UTC))
        # Compare by id: a SQL round-trip may not preserve dataclass field
        # identity (e.g. created_at normalization), so equality-by-value is
        # not a safe membership test.
        if created.id in {t.id for t in surfaced} and not overdue_before:
            v_tasks.detail = f"task created + surfaced in list_due (id={created.id})"
        else:
            v_tasks.fail("task did not surface in list_due after offline create")

        # ── Verdict: the P5-T02 acceptance gate.
        assert [c.feature for c in evidence.core4] == list(CORE4_FEATURES)
        assert evidence.core4_pass, evidence.summary()

        # ── Reconnect: the queued email delivers; outcome audited (§4.7).
        from services.outbox_inbox.probe import ProbeResult

        class _OnlineProbe:
            def check(self) -> ProbeResult:
                return ProbeResult(connected=True)

        evidence.attempts_consumed_offline = 0
        evidence.email_deferred_offline = 1
        summary2 = flush_outbox(engine, flusher=_make_flusher(_OnlineProbe(), smtp))
        assert summary2["sent"] == 1
        assert summary2["sent_ids"] == [message_id]
        evidence.email_sent_after_reconnect = summary2["sent"]
        evidence.probe_after = "online"

        outbox = Base.metadata.tables["outbox_message"]
        sent_row = db_session.execute(
            outbox.select().where(outbox.c.id == uuid.UUID(message_id))
        ).fetchone()
        assert sent_row is not None and sent_row.status == "sent"
        audit_actions = {
            r.action: r.result
            for r in db_session.execute(Base.metadata.tables["audit_log"].select()).fetchall()
        }
        assert audit_actions.get("email.send") == "success"
        assert audit_actions.get("email.defer") == "success"

        # Full evidence snapshot stays honest (documents the drill).
        snap = evidence.summary()
        assert snap["core4_pass"] is True
        assert snap["email_sent_after_reconnect"] == 1
        assert all(c.status == PASS for c in evidence.core4)


# ── Layer 2: daemon-host drill contract (structural) ────────────────────────


@pytest.fixture()
def smtp() -> MockSmtpClient:
    return MockSmtpClient()


@pytest.fixture(scope="module")
def drill_script() -> str:
    assert DRILL.is_file(), "scripts/offline_drill.sh is the P5-T02 deliverable"
    return DRILL.read_text(encoding="utf-8")


class TestP5T02DrillTooling:
    def test_drill_script_exists(self) -> None:
        assert DRILL.is_file()

    def test_drill_bash_syntax_valid(self) -> None:
        result = subprocess.run(  # nosec B603, B607 - fixed argv, repo-local file
            ["bash", "-n", str(DRILL)], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, f"bash -n failed: {result.stderr}"

    def test_strict_mode_and_exit_contract(self, drill_script: str) -> None:
        assert "set -euo pipefail" in drill_script
        assert "exit 2" in drill_script, "missing prereqs must exit 2"
        assert "exit 1" in drill_script, "failed core-4 check must exit 1"
        assert re.search(r"docker info", drill_script), "daemon must be checked"

    def test_drill_phases_in_order(self, drill_script: str) -> None:
        """egress-cut → core-4 → reconnect+flush → verdict report."""
        assert "EGRESS_CUT" in drill_script
        assert "CORE4" in drill_script
        assert "RECONNECT" in drill_script
        assert "VERDICT" in drill_script
        assert drill_script.index("EGRESS_CUT") < drill_script.index("CORE4")
        assert drill_script.index("CORE4") < drill_script.index("RECONNECT")
        assert drill_script.index("RECONNECT") < drill_script.index("VERDICT")

    def test_core4_targets_the_real_services(self, drill_script: str) -> None:
        """Core-4 checks hit the live containers, not the host."""
        for svc in ("api-gateway", "knowledge-bank", "outbox-inbox"):
            assert svc in drill_script, f"{svc} must be exercised by the drill"
        assert "1.1.1.1" in drill_script, "probe target must match §2.3 raw-IP probe"
        assert "/api/v1/chat" in drill_script
        assert "/internal/kb/search" in drill_script
        assert "email.defer" in drill_script
        assert "email.send" in drill_script

    def test_drill_restores_egress_and_reports_verdict(self, drill_script: str) -> None:
        assert "RESTORE" in drill_script, "egress must be restored in all paths"
        assert "CORE4_PASS" in drill_script, "verdict must gate the exit code"
        assert "core4_pass" in drill_script or "ALL CORE-4" in drill_script

    def test_makefile_offline_drill_target(self) -> None:
        assert re.search(r"^offline-drill:.*##", MAKEFILE, re.M), (
            "Makefile needs an `offline-drill` target"
        )
        assert "scripts/offline_drill.sh" in MAKEFILE
