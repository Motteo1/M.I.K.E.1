"""Approval lifecycle hardening: TTL enforcement and atomic decisions.

An approval past ``expires_at`` is terminal on every channel (UI + Telegram),
never approvable. Decisions use a conditional ``UPDATE ... WHERE status =
'pending'`` so a concurrent second decision cannot overwrite the first, and the
row update plus its audit entry commit in the same transaction.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest  # noqa: TC002 - runtime pytest.MonkeyPatch annotation

from mike_common.db import Base
from mike_common.security.service_tokens import ServiceTokenMinter
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _insert_approval(
    session: Session,
    user_id: str,
    *,
    expires_in: timedelta = timedelta(hours=1),
    **overrides: object,
) -> str:
    approval_id = str(uuid.uuid4())
    defaults: dict[str, object] = {
        "id": uuid.UUID(approval_id),
        "requester": uuid.UUID(user_id),
        "actor_service": "agent-planner",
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
        "expires_at": datetime.now(UTC) + expires_in,
        "mfa_required": False,
        "status": "pending",
        "created_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    session.execute(Base.metadata.tables["approval_request"].insert().values(**defaults))
    session.commit()
    return approval_id


def _row(session: Session, approval_id: str) -> Any:
    table = Base.metadata.tables["approval_request"]
    return session.execute(
        table.select().where(table.c.id == uuid.UUID(approval_id))
    ).fetchone()


class TestExpiryEnforcement:
    def test_approve_expired_returns_410_and_expires_row(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(
            db_session, user["user_id"], expires_in=timedelta(minutes=-1)
        )
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers
        )
        assert resp.status_code == 410, resp.text
        row = _row(db_session, approval_id)
        assert row is not None and row.status == "expired"
        assert row.approval_token_hash is None, "an expired approval must not mint a token"

        audit = Base.metadata.tables["audit_log"]
        denied = db_session.execute(
            audit.select().where(audit.c.action == "approval.approve")
        ).fetchall()
        assert any(a.result == "denied" for a in denied)

    def test_reject_expired_returns_410(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(
            db_session, user["user_id"], expires_in=timedelta(seconds=-1)
        )
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/reject", headers=headers
        )
        assert resp.status_code == 410
        row = _row(db_session, approval_id)
        assert row is not None and row.status == "expired"

    def test_list_marks_stale_pending_rows_expired(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(
            db_session, user["user_id"], expires_in=timedelta(minutes=-5)
        )
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200
        statuses = {item["id"]: item["status"] for item in resp.json()["items"]}
        assert statuses[approval_id] == "expired"
        row = _row(db_session, approval_id)
        assert row is not None and row.status == "expired"

    def test_fresh_pending_row_still_approvable(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        approval_id = _insert_approval(db_session, user["user_id"])
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers
        )
        assert resp.status_code == 200, resp.text
        row = _row(db_session, approval_id)
        assert row is not None and row.status == "approved"


class TestBatchExpiry:
    def test_batch_approves_fresh_and_expires_stale(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        batch_id = uuid.uuid4()
        db_session.execute(
            Base.metadata.tables["approval_batch"].insert().values(
                id=batch_id,
                user_id=uuid.UUID(user["user_id"]),
                title="batch",
                max_tier=1,
                size=2,
                status="pending",
            )
        )
        db_session.commit()
        fresh = _insert_approval(db_session, user["user_id"], batch_id=batch_id)
        stale = _insert_approval(
            db_session, user["user_id"], batch_id=batch_id, expires_in=timedelta(minutes=-1)
        )
        headers = get_auth_header(client)
        resp = client.post(
            f"/api/v1/batches/{batch_id}/approve-all", json={}, headers=headers
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["approved"] == 1
        assert body["expired"] == 1
        assert body["items"] == [fresh]

        fresh_row = _row(db_session, fresh)
        stale_row = _row(db_session, stale)
        assert fresh_row is not None and fresh_row.status == "approved"
        assert stale_row is not None and stale_row.status == "expired"


class TestInternalChannelExpiry:
    def test_telegram_decision_on_expired_row_refused(
        self,
        client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import base64

        user = create_user(db_session)
        chat_id = 515151
        db_session.execute(
            Base.metadata.tables["user"]
            .update()
            .where(Base.metadata.tables["user"].c.id == uuid.UUID(user["user_id"]))
            .values(telegram_chat_id=chat_id)
        )
        db_session.commit()
        approval_id = _insert_approval(
            db_session, user["user_id"], expires_in=timedelta(minutes=-1)
        )
        minter = ServiceTokenMinter(secret=base64.b64encode(b"x" * 32).decode())
        monkeypatch.setattr(
            "services.api_gateway.routers.internal._load_minter", lambda: minter
        )
        token = minter.mint("telegram-bot", "api-gateway")
        resp = client.post(
            "/internal/approvals/decide",
            json={"chat_id": chat_id, "request_id": approval_id, "action": "approve"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert resp.status_code == 410, resp.text
        row = _row(db_session, approval_id)
        assert row is not None and row.status == "expired"
