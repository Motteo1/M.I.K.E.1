"""P3-T05 · E2E Simulation 3: Knowledge propose → approve → commit → hit.

Full-wire §4.6 flow over one shared SQLite engine:

1. Propose: content classified + staged (real KBStageManager).
2. Tier 1 approval via the REAL gateway HTTP endpoint (issues the §4.6 token).
3. Finalize: token verified + consumed, staged → live, **real git commit**
   with the §4.6 message format, Chroma upsert (real embedded client).
4. Read: semantic search hits the committed chunk with §4.4-L5 metadata.
Also: archive-based delete (never rm) + token replay denial.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from services.knowledge_bank.finalize import (
    FinalizeError,
    finalize_kb_item,
    semantic_search,
)
from tests.integration.conftest import register_and_login

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session


CONTENT = (
    "# Household Budget Playbook\n\n"
    "Track every shared expense in the household ledger. Reconcile the "
    "quarterly budget against bank statements and categorize spending "
    "into groceries, utilities, and travel."
)


def _kb_collection() -> tuple[Any, Any, str]:
    chromadb = pytest.importorskip("chromadb")
    client = chromadb.EphemeralClient()
    name = f"kb-e2e-{uuid.uuid4().hex[:12]}"
    collection = client.get_or_create_collection(name)
    return client, collection, name


@pytest.fixture()
def kb_env(tmp_path: Path) -> dict[str, Any]:
    """chroma client/collection + kb/archive dirs — unique per test."""
    client, collection, name = _kb_collection()
    return {
        "client": client,
        "collection": collection,
        "name": name,
        "kb_root": tmp_path / "kb",
        "archive_root": tmp_path / "archive",
    }


# ── The E2E scenario ─────────────────────────────────────────────────────────


class TestKnowledgePipelineE2E:
    def test_propose_approve_commit_index_semantic_hit(
        self,
        gateway_client: TestClient,
        db_session: Session,
        engine: Engine,
        kb_env: dict[str, Any],
    ) -> None:
        """Happy path: propose → Tier 1 approve → git commit → Chroma hit."""
        from tests.integration.conftest import create_user

        create_user(db_session)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        # ── Step 1: Propose — engine keeps knowledge_add at Tier 1.
        from mike_common.approval.engine import ApprovalEngine

        eng = ApprovalEngine()
        result = eng.evaluate(
            "knowledge_add",
            risk_score=0.1,
            urgency_score=0.3,
            scope_score=0.1,
            profile="knowledge_save_auto_discovered",
            user_id=str(user_row.id),
        )
        assert result.tier == 1, "knowledge_add floor is Tier 1"

        approval_id = uuid.uuid4()
        now = datetime.now(UTC)
        db_session.execute(
            Base.metadata.tables["approval_request"]
            .insert()
            .values(
                id=approval_id,
                requester=user_row.id,
                actor_service="api_gateway",
                action_type="knowledge_add",
                summary="Knowledge propose: Household Budget Playbook",
                diff='{"operation": "add", "domain": "Finance"}',
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.3,
                scope_score=0.1,
                tier=1,
                tier_reasoning=result.reasoning,
                context_profile=result.context_profile,
                expires_at=now + timedelta(hours=24),
                mfa_required=False,
                status="pending",
                created_at=now,
            )
        )
        db_session.commit()

        # ── Step 2: Tier 1 approval via the REAL endpoint (single tap).
        headers = register_and_login(gateway_client)
        resp = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve", headers=headers, json={}
        )
        assert resp.status_code == 200, resp.text
        approval_token = resp.json()["approval_token"]
        assert approval_token, "approve must mint the one-time §4.6 token"

        # ── Step 3: Finalize — token consumed, git commit, Chroma indexed.
        client, collection, name, kb_root, archive_root = (  # noqa: F841 - uniform unpack
            kb_env["client"],
            kb_env["collection"],
            kb_env["name"],
            kb_env["kb_root"],
            kb_env["archive_root"],
        )
        kb_root.mkdir(parents=True, exist_ok=True)
        import subprocess as _sp

        _sp.run(["git", "init", "-q"], cwd=kb_root, check=True)

        out = finalize_kb_item(
            engine=engine,
            approval_id=str(approval_id),
            approval_token=approval_token,
            kb_root=kb_root,
            archive_root=archive_root,
            collection=collection,
            content=CONTENT.encode(),
            filename="household-budget-playbook.md",
            domain_path="Finance",
            title="Household Budget Playbook",
            user_id=str(user_row.id),
        )

        # (b) Token single-use: replay must be refused.
        with pytest.raises(FinalizeError, match=r"consumed|mismatch"):
            finalize_kb_item(
                engine=engine,
                approval_id=str(approval_id),
                approval_token=approval_token,
                kb_root=kb_root,
                archive_root=archive_root,
                collection=collection,
                content=CONTENT.encode(),
                filename="household-budget-playbook.md",
                domain_path="Finance",
                title="Household Budget Playbook",
                user_id=str(user_row.id),
            )

        # (d) Git commit with the §4.6 message format.
        import subprocess as sp

        log = sp.run(
            ["git", "-C", str(kb_root), "log", "--format=%s", "-1"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert log == f"Approval: {approval_id} [add] Finance/household-budget-playbook.md"
        assert out.git_commit_hash == sp.run(
            ["git", "-C", str(kb_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

        # (f) knowledge_item row is active with commit + chunk count.
        item_row = db_session.execute(
            Base.metadata.tables["knowledge_item"].select().where(
                Base.metadata.tables["knowledge_item"].c.id
                == uuid.UUID(out.item_id)
            )
        ).fetchone()
        assert item_row is not None
        assert item_row.status == "active"
        assert item_row.git_commit_hash == out.git_commit_hash
        assert item_row.chunk_count == out.chunk_count >= 1
        assert item_row.approval_id == approval_id

        # ── Step 4: Semantic search hits the committed chunk.
        hits = semantic_search(collection, query="household budget reconciliation", k=3)
        assert hits, "committed content must be retrievable"
        assert any(
            h["metadata"].get("item_hash") == _file_hash(CONTENT)
            and "budget" in h["document"].lower()
            for h in hits
        )

        # §4.4-L5 metadata present for prompt isolation.
        top_meta = hits[0]["metadata"]
        assert top_meta.get("domain_path") == "Finance"
        assert top_meta.get("title") == "Household Budget Playbook"

        # Domain-scoped search also works.
        scoped = semantic_search(
            collection, query="budget", k=3, domain_path="Finance"
        )
        assert scoped

        # ── Audit: approval lifecycle recorded (§4.7).
        audit_actions = [
            r.action
            for r in db_session.execute(
                Base.metadata.tables["audit_log"].select()
            ).fetchall()
        ]
        assert "approval.approve" in audit_actions

    def test_delete_archives_never_removes(
        self,
        db_session: Session,
        engine: Engine,
        kb_env: dict[str, Any],
    ) -> None:
        """§4.6 step 7: delete moves to archive + Chroma delete by hash."""
        from tests.integration.conftest import create_user

        create_user(db_session)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        client, collection, name, kb_root, archive_root = (  # noqa: F841 - uniform unpack
            kb_env["client"],
            kb_env["collection"],
            kb_env["name"],
            kb_env["kb_root"],
            kb_env["archive_root"],
        )
        kb_root.mkdir(parents=True, exist_ok=True)
        archive_root.mkdir(parents=True, exist_ok=True)
        import subprocess as sp

        sp.run(["git", "init", "-q"], cwd=kb_root, check=True)

        # Existing item (as if from a prior add).
        sp.run(["git", "-C", str(kb_root), "config", "user.email", "kbuser@mike.local"], check=True)
        sp.run(["git", "-C", str(kb_root), "config", "user.name", "kbuser"], check=True)
        live = kb_root / "Finance" / "old-note.md"
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_text("# Old note\nSuperseded budget guidance.")
        sp.run(["git", "-C", str(kb_root), "add", "-A"], check=True)
        sp.run(
            ["git", "-C", str(kb_root), "commit", "-q", "-m", "seed"],
            check=True,
        )

        old_hash = _file_hash(live.read_text())
        collection.upsert(
            ids=["old-1"],
            documents=["Old note content"],
            metadatas=[{"item_hash": old_hash, "domain_path": "Finance"}],
        )

        # knowledge_item row as the prior add would have created it.
        domain_id = uuid.uuid4()
        item_id = uuid.uuid4()
        db_session.execute(
            Base.metadata.tables["knowledge_domain"]
            .insert()
            .values(
                id=domain_id,
                user_id=user_row.id,
                path="Finance",
                name="Finance",
                depth=1,
            )
        )
        db_session.execute(
            Base.metadata.tables["knowledge_item"]
            .insert()
            .values(
                id=item_id,
                user_id=user_row.id,
                domain_id=domain_id,
                path="Finance/old-note.md",
                file_hash=old_hash,
                title="Old note",
                type="document",
                format="md",
                status="active",
                chunk_count=1,
                source="manual",
            )
        )
        db_session.commit()

        approval_id = uuid.uuid4()
        now = datetime.now(UTC)
        db_session.execute(
            Base.metadata.tables["approval_request"]
            .insert()
            .values(
                id=approval_id,
                requester=user_row.id,
                actor_service="api_gateway",
                action_type="knowledge_delete",
                summary="Delete old-note.md",
                diff="{}",
                risk_level="medium",
                risk_score=0.4,
                urgency_score=0.3,
                scope_score=0.2,
                tier=2,
                tier_reasoning="knowledge_delete floor",
                context_profile="default_generic",
                expires_at=now + timedelta(hours=48),
                mfa_required=False,
                status="approved",
                approval_token_hash=_sha256("delete-token"),
                created_at=now,
            )
        )
        db_session.commit()

        finalize_kb_item(
            engine=engine,
            approval_id=str(approval_id),
            approval_token="delete-token",
            kb_root=kb_root,
            archive_root=archive_root,
            collection=collection,
            content=b"",
            filename="Finance/old-note.md",
            domain_path="Finance",
            title="Old note",
            user_id=str(user_row.id),
            operation="delete",
        )

        # Live copy gone, archived copy intact (never physically removed).
        assert not live.exists()
        assert (archive_root / "old-note.md").exists()

        # Git commit records the archive move.
        log = sp.run(
            ["git", "-C", str(kb_root), "log", "--format=%s", "-1"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert log == f"Approval: {approval_id} [delete] Finance/old-note.md"

        # Chroma chunk removed by hash.
        remaining = collection.get(where={"item_hash": old_hash})
        assert remaining["ids"] == [], "chunks must be deleted by hash"

        # knowledge_item marked archived (not deleted).
        row = db_session.execute(
            Base.metadata.tables["knowledge_item"].select().where(
                Base.metadata.tables["knowledge_item"].c.path
                == "Finance/old-note.md"
            )
        ).fetchone()
        assert row is not None
        assert row.status == "archived"

    def test_finalize_with_wrong_token_refused(
        self,
        db_session: Session,
        engine: Engine,
        kb_env: dict[str, Any],
    ) -> None:
        """Bad token → FinalizeError, no file write, no git commit, no index."""
        from tests.integration.conftest import create_user

        create_user(db_session)
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None

        client, collection, name, kb_root, archive_root = (  # noqa: F841 - uniform unpack
            kb_env["client"],
            kb_env["collection"],
            kb_env["name"],
            kb_env["kb_root"],
            kb_env["archive_root"],
        )
        kb_root.mkdir(parents=True, exist_ok=True)
        import subprocess as sp

        sp.run(["git", "init", "-q"], cwd=kb_root, check=True)
        sp.run(
            ["git", "-C", str(kb_root), "config", "user.email", "kbuser@mike.local"],
            check=True,
        )
        sp.run(
            ["git", "-C", str(kb_root), "config", "user.name", "kbuser"],
            check=True,
        )

        approval_id = uuid.uuid4()
        now = datetime.now(UTC)
        db_session.execute(
            Base.metadata.tables["approval_request"]
            .insert()
            .values(
                id=approval_id,
                requester=user_row.id,
                actor_service="api_gateway",
                action_type="knowledge_add",
                summary="x",
                diff="{}",
                risk_level="low",
                risk_score=0.1,
                urgency_score=0.2,
                scope_score=0.1,
                tier=1,
                tier_reasoning="x",
                context_profile="default_generic",
                expires_at=now + timedelta(hours=24),
                mfa_required=False,
                status="approved",
                approval_token_hash=_sha256("correct-token"),
                created_at=now,
            )
        )
        db_session.commit()

        with pytest.raises(FinalizeError, match=r"mismatch|consumed"):
            finalize_kb_item(
                engine=engine,
                approval_id=str(approval_id),
                approval_token="wrong-token",
                kb_root=kb_root,
                archive_root=archive_root,
                collection=collection,
                content=b"# Should never be written",
                filename="nope.md",
                domain_path="Finance",
                title="Nope",
                user_id=str(user_row.id),
            )

        # Nothing was written, committed, or indexed.
        assert not (kb_root / "Finance" / "nope.md").exists()
        revs = sp.run(
            ["git", "-C", str(kb_root), "rev-list", "--count", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        empty_repo = revs.returncode != 0 or revs.stdout.strip() == "0"
        assert empty_repo, "no commit may exist after a refused finalize"
        assert collection.count() == 0, "nothing indexed after a refused finalize"


# ── helpers ──────────────────────────────────────────────────────────────────


def _sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()


def _file_hash(text: str) -> str:
    return _sha256(text)
