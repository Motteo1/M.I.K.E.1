"""P2-T05: API Gateway — Approval endpoints (list, detail, approve, reject, batch).

P3-T11 additions: Tier 2 second-factor enforcement (D1), requester scoping
(D4), and the §3.2 batch endpoints (D2).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from mike_common.db import Base
from mike_common.security.passwords import hash_pin
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _insert_approval(session: Session, user_id: str, **overrides: object) -> str:
    """Insert an approval_request row and return its ID."""
    approval_id = str(uuid.uuid4())
    defaults: dict[str, object] = {
        "id": uuid.UUID(approval_id),
        "requester": uuid.UUID(user_id),
        "actor_service": "api-gateway",
        "action_type": "knowledge_add",
        "summary": "Add note",
        "diff": "{}",
        "risk_level": "low",
        "risk_score": 0.1,
        "urgency_score": 0.1,
        "scope_score": 0.1,
        "tier": 1,
        "tier_reasoning": "test",
        "context_profile": "default_generic",
        "expires_at": datetime.now(UTC) + timedelta(days=1),
        "mfa_required": False,
        "status": "pending",
        "created_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    table = Base.metadata.tables.get("approval_request")
    if table is not None:
        session.execute(table.insert().values(**defaults))
        session.commit()
    return approval_id


def _set_ui_pin(session: Session, user_id: str, pin: str) -> None:
    """Store a UI PIN hash on the user row (§4.2 Tier 2 second factor)."""
    user_table = Base.metadata.tables["user"]
    session.execute(
        user_table.update()
        .where(user_table.c.id == uuid.UUID(user_id))
        .values(ui_pin_hash=hash_pin(pin))
    )
    session.commit()


class TestApprovalList:
    def test_list_empty(self, client: TestClient, db_session: Session) -> None:
        create_user(db_session)
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_list_with_items(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        _insert_approval(db_session, user["user_id"])
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1


class TestApprovalDetail:
    def test_detail_not_found(self, client: TestClient, db_session: Session) -> None:
        create_user(db_session)
        headers = get_auth_header(client)
        resp = client.get(f"/api/v1/approvals/{uuid.uuid4()}", headers=headers)
        assert resp.status_code == 404


class TestApprovalActions:
    def test_approve_requires_auth(self, client: TestClient) -> None:
        resp = client.post(f"/api/v1/approvals/{uuid.uuid4()}/approve", json={})
        assert resp.status_code == 401

    def test_reject_requires_auth(self, client: TestClient) -> None:
        resp = client.post(f"/api/v1/approvals/{uuid.uuid4()}/reject", json={"reason": "no"})
        assert resp.status_code == 401

    def test_approve_nonexistent(self, client: TestClient, db_session: Session) -> None:
        create_user(db_session)
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{uuid.uuid4()}/approve", json={}, headers=headers)
        assert resp.status_code == 404

    def test_reject_nonexistent(self, client: TestClient, db_session: Session) -> None:
        create_user(db_session)
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{uuid.uuid4()}/reject", headers=headers)
        assert resp.status_code == 404

    def test_approve_already_approved(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], status="approved")
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        assert resp.status_code == 400

    def test_reject_already_rejected(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], status="rejected")
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/reject", headers=headers)
        assert resp.status_code == 400

    def test_detail_found(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"])
        headers = get_auth_header(client)
        resp = client.get(f"/api/v1/approvals/{approval_id}", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["action_type"] == "knowledge_add"

    def test_approve_pending(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], status="pending")
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_reject_pending(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], status="pending")
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/reject", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"

    def test_list_with_filter(self, client: TestClient, db_session: Session) -> None:
        user = create_user(db_session)
        _insert_approval(db_session, user["user_id"], status="approved")
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals?status_filter=approved", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1


# ── P3-T11 D1: §4.2 Tier 2 second factor (password OR UI PIN) ──────────────


class TestTier2SecondFactor:
    def test_approve_tier2_without_factor_denied(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        assert resp.status_code == 403

    def test_approve_tier2_wrong_password_denied(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            json={"password": "definitely-not-the-password"},
            headers=headers,
        )
        assert resp.status_code == 403

    def test_approve_tier2_wrong_pin_denied(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        _set_ui_pin(db_session, user["user_id"], "2468")
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            json={"ui_pin": "0000"},
            headers=headers,
        )
        assert resp.status_code == 403

    def test_approve_tier2_with_password_approved(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            json={"password": user["password"]},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_approve_tier2_with_pin_approved(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        _set_ui_pin(db_session, user["user_id"], "2468")
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            json={"ui_pin": "2468"},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_tier2_denial_is_audited(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        audit = Base.metadata.tables["audit_log"]
        rows = db_session.execute(
            audit.select().where(audit.c.result == "denied")
        ).fetchall()
        assert rows, "tier 2 factor denial must be audit-logged (§4.7)"

    def test_tier2_denial_leaves_request_pending(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], tier=2)
        headers = get_auth_header(client)
        client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        row = db_session.execute(
            Base.metadata.tables["approval_request"]
            .select()
            .where(Base.metadata.tables["approval_request"].c.id == uuid.UUID(approval_id))
        ).fetchone()
        assert row is not None and row.status == "pending"

    def test_approve_tier1_needs_no_factor(
        self, client: TestClient, db_session: Session
    ) -> None:
        """Guard: the Tier 2 requirement must not leak into Tier 1."""
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"], tier=1)
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        assert resp.status_code == 200


# ── P3-T11 D4: list/detail/act scoped to the requester ─────────────────────


class TestRequesterScoping:
    def test_list_scoped_to_current_user(
        self, client: TestClient, db_session: Session
    ) -> None:
        alice = create_user(db_session, username="alice")
        bob = create_user(db_session, username="bob")
        _insert_approval(db_session, alice["user_id"], summary="alice-item")
        _insert_approval(db_session, bob["user_id"], summary="bob-item")
        headers = get_auth_header(client, username="alice")
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200
        summaries = [item["summary"] for item in resp.json()["items"]]
        assert summaries and all(s == "alice-item" for s in summaries)

    def test_detail_of_other_user_hidden(
        self, client: TestClient, db_session: Session
    ) -> None:
        alice = create_user(db_session, username="alice")
        create_user(db_session, username="bob")
        approval_id = _insert_approval(db_session, alice["user_id"])
        headers = get_auth_header(client, username="bob")
        resp = client.get(f"/api/v1/approvals/{approval_id}", headers=headers)
        assert resp.status_code == 404

    def test_detail_of_owner_visible(
        self, client: TestClient, db_session: Session
    ) -> None:
        alice = create_user(db_session, username="alice")
        approval_id = _insert_approval(db_session, alice["user_id"])
        headers = get_auth_header(client, username="alice")
        resp = client.get(f"/api/v1/approvals/{approval_id}", headers=headers)
        assert resp.status_code == 200

    def test_approve_of_other_users_request_denied(
        self, client: TestClient, db_session: Session
    ) -> None:
        alice = create_user(db_session, username="alice")
        create_user(db_session, username="bob")
        approval_id = _insert_approval(db_session, alice["user_id"])
        headers = get_auth_header(client, username="bob")
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers
        )
        assert resp.status_code == 403

    def test_reject_of_other_users_request_denied(
        self, client: TestClient, db_session: Session
    ) -> None:
        alice = create_user(db_session, username="alice")
        create_user(db_session, username="bob")
        approval_id = _insert_approval(db_session, alice["user_id"])
        headers = get_auth_header(client, username="bob")
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/reject", headers=headers
        )
        assert resp.status_code == 403


# ── P3-T11 D2: §3.2 batch endpoints (approve-all / reject-all) ─────────────


class TestBatchEndpoints:
    @staticmethod
    def _make_batch(session: Session, user_id: str, n: int = 3, **overrides: Any) -> tuple[str, list[str]]:
        batch_id = uuid.uuid4()
        session.execute(
            Base.metadata.tables["approval_batch"].insert().values(
                id=batch_id,
                user_id=uuid.UUID(user_id),
                title="test batch",
                max_tier=int(overrides.get("tier", 1)),
                size=n,
                status="pending",
            )
        )
        session.commit()
        ids = [
            _insert_approval(session, user_id, batch_id=batch_id, **overrides)
            for _ in range(n)
        ]
        return str(batch_id), ids

    @staticmethod
    def _batch_rows(session: Session, batch_id: str) -> list[Any]:
        table = Base.metadata.tables["approval_request"]
        return list(
            session.execute(
                table.select().where(table.c.batch_id == uuid.UUID(batch_id))
            ).fetchall()
        )

    def test_approve_all_approves_pending_items(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        batch_id, _ = self._make_batch(db_session, user["user_id"])
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/batches/{batch_id}/approve-all", json={}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["approved"] == 3
        rows = self._batch_rows(db_session, batch_id)
        assert all(r.status == "approved" for r in rows)

    def test_reject_all_rejects_pending_items(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        batch_id, _ = self._make_batch(db_session, user["user_id"])
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/batches/{batch_id}/reject-all", json={}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["rejected"] == 3
        rows = self._batch_rows(db_session, batch_id)
        assert all(r.status == "rejected" for r in rows)

    def test_batch_unknown_returns_404(
        self, client: TestClient, db_session: Session
    ) -> None:
        create_user(db_session)
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/batches/{uuid.uuid4()}/approve-all", json={}, headers=headers)
        assert resp.status_code == 404

    def test_batch_skips_already_resolved(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        batch_id = str(uuid.uuid4())
        session_batch = Base.metadata.tables["approval_batch"]
        db_session.execute(
            session_batch.insert().values(
                id=uuid.UUID(batch_id),
                user_id=uuid.UUID(user["user_id"]),
                title="test batch",
                max_tier=1,
                size=3,
                status="pending",
            )
        )
        db_session.commit()
        resolved = _insert_approval(
            db_session, user["user_id"], batch_id=uuid.UUID(batch_id), status="approved"
        )
        _insert_approval(db_session, user["user_id"], batch_id=uuid.UUID(batch_id))
        _insert_approval(db_session, user["user_id"], batch_id=uuid.UUID(batch_id))
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/batches/{batch_id}/approve-all", json={}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["approved"] == 2
        rows = {str(r.id): r.status for r in self._batch_rows(db_session, batch_id)}
        assert rows[resolved] == "approved"  # untouched earlier decision

    def test_batch_with_tier2_requires_factor(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        batch_id, _ = self._make_batch(db_session, user["user_id"], n=2, tier=2)
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/batches/{batch_id}/approve-all", json={}, headers=headers)
        assert resp.status_code == 403
        rows = self._batch_rows(db_session, batch_id)
        assert all(r.status == "pending" for r in rows)

    def test_batch_with_tier2_factor_approves(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        batch_id, _ = self._make_batch(db_session, user["user_id"], n=2, tier=2)
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/batches/{batch_id}/approve-all",
            json={"password": user["password"]},
            headers=headers,
        )
        assert resp.status_code == 200
        assert resp.json()["approved"] == 2

    def test_batch_of_other_user_denied(
        self, client: TestClient, db_session: Session
    ) -> None:
        alice = create_user(db_session, username="alice")
        create_user(db_session, username="bob")
        batch_id, _ = self._make_batch(db_session, alice["user_id"])
        headers = get_auth_header(client, username="bob")
        resp = client.post(f"/api/v1/batches/{batch_id}/approve-all", json={}, headers=headers)
        assert resp.status_code == 403
