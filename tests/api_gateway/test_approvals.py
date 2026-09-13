"""P2-T05: API Gateway — Approval endpoints (list, detail, approve, reject, batch)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from mike_common.db import Base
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
        "expires_at": datetime.now(UTC),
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


class TestApprovalList:
    def test_list_empty(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_list_with_items(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        _insert_approval(db_session, user["user_id"])  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1


class TestApprovalDetail:
    def test_detail_not_found(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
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

    def test_approve_nonexistent(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{uuid.uuid4()}/approve", json={}, headers=headers)
        assert resp.status_code == 404

    def test_reject_nonexistent(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{uuid.uuid4()}/reject", headers=headers)
        assert resp.status_code == 404

    def test_approve_already_approved(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        approval_id = _insert_approval(db_session, user["user_id"], status="approved")  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        assert resp.status_code == 400

    def test_reject_already_rejected(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        approval_id = _insert_approval(db_session, user["user_id"], status="rejected")  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/reject", headers=headers)
        assert resp.status_code == 400

    def test_detail_found(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        approval_id = _insert_approval(db_session, user["user_id"])  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get(f"/api/v1/approvals/{approval_id}", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["action_type"] == "knowledge_add"

    def test_approve_pending(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        approval_id = _insert_approval(db_session, user["user_id"], status="pending")  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_reject_pending(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        approval_id = _insert_approval(db_session, user["user_id"], status="pending")  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(f"/api/v1/approvals/{approval_id}/reject", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"

    def test_list_with_filter(self, client: TestClient, db_session: object) -> None:
        user = create_user(db_session)  # type: ignore[arg-type]
        _insert_approval(db_session, user["user_id"], status="approved")  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals?status_filter=approved", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["total"] >= 1
