"""P3-T02 · API Gateway ↔ PostgreSQL (SQLite-harness) integration tests.

Real FastAPI app + real JWT RS256 manager + real Argon2id hashing, persisted
to a schema-complete SQLite database.  Covers the full auth→JWT→gated
approvals/chat path and conversation persistence across requests.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from mike_common.db import Base
from tests.integration.conftest import create_user, register_and_login

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


class TestAuthToIntegration:
    def test_register_login_and_gated_access(
        self, gateway_client: TestClient, db_session: Session
    ) -> None:
        # Register via the real endpoint (Argon2id hash + JWT issuance).
        username = f"integ-{uuid.uuid4().hex[:8]}"
        resp = gateway_client.post(
            "/auth/register", json={"username": username, "password": "integration-pass-123"}
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["access_token"] and body["refresh_token"]

        # User row persisted with a real Argon2id hash.
        user_table = Base.metadata.tables["user"]
        row = db_session.execute(
            user_table.select().where(user_table.c.username == username)
        ).fetchone()
        assert row is not None
        assert row.password_hash.startswith("$argon2")

        # Gated route with the fresh token.
        headers = {"Authorization": f"Bearer {body['access_token']}"}
        me = gateway_client.get("/api/v1/approvals", headers=headers)
        assert me.status_code == 200
        assert me.json() == {"total": 0, "by_tier": {}, "items": []}

    def test_gated_routes_reject_anonymous(self, gateway_client: TestClient) -> None:
        assert gateway_client.get("/api/v1/approvals").status_code == 401
        assert (
            gateway_client.post(
                "/api/v1/chat", json={"message": "hello"}
            ).status_code
            == 401
        )

    def test_login_wrong_password_401(
        self, gateway_client: TestClient, db_session: Session
    ) -> None:
        create_user(db_session)
        resp = gateway_client.post(
            "/auth/login", json={"username": "integration-pass-123", "password": "nope-nope"}
        )
        assert resp.status_code == 401


class TestApprovalsFlow:
    def test_approve_persists_across_services(
        self, gateway_client: TestClient, db_session: Session
    ) -> None:
        headers = register_and_login(gateway_client)
        from tests.integration.conftest import (
            INTEGRATION_PASSWORD,
            insert_approval,
            jwt_sub,
        )

        approval_id = insert_approval(
            db_session,
            action_type="deploy_tool",
            tier=2,
            requester=uuid.UUID(jwt_sub(headers)),
        )

        listing = gateway_client.get("/api/v1/approvals", headers=headers)
        assert listing.status_code == 200
        payload = listing.json()
        assert payload["total"] == 1
        assert payload["items"][0]["id"] == str(approval_id)
        assert payload["items"][0]["tier"] == 2
        assert payload["by_tier"] == {"2": 1}

        detail = gateway_client.get(
            f"/api/v1/approvals/{approval_id}", headers=headers
        )
        assert detail.status_code == 200
        assert detail.json()["status"] == "pending"

        approve = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve",
            headers=headers,
            json={"comment": "ship it", "password": INTEGRATION_PASSWORD},
        )
        assert approve.status_code == 200
        assert approve.json()["status"] == "approved"

        # Re-approving a decided request must fail (state machine on the row).
        again = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/approve", headers=headers, json={}
        )
        assert again.status_code == 400

        # Persisted in the shared DB (visible to other services).
        approval_table = Base.metadata.tables["approval_request"]
        row = db_session.execute(
            approval_table.select().where(approval_table.c.id == approval_id)
        ).fetchone()
        assert row is not None
        assert row.status == "approved"

    def test_reject_flow(self, gateway_client: TestClient, db_session: Session) -> None:
        headers = register_and_login(gateway_client)
        from tests.integration.conftest import insert_approval, jwt_sub

        approval_id = insert_approval(
            db_session, status="pending", tier=1, requester=uuid.UUID(jwt_sub(headers))
        )
        resp = gateway_client.post(
            f"/api/v1/approvals/{approval_id}/reject", headers=headers
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "rejected"

    def test_unknown_approval_404(self, gateway_client: TestClient) -> None:
        headers = register_and_login(gateway_client)
        resp = gateway_client.get(
            f"/api/v1/approvals/{uuid.uuid4()}", headers=headers
        )
        assert resp.status_code == 404

    def test_tier_filter(self, gateway_client: TestClient, db_session: Session) -> None:
        headers = register_and_login(gateway_client)
        from tests.integration.conftest import insert_approval, jwt_sub

        owner = uuid.UUID(jwt_sub(headers))
        t1 = insert_approval(db_session, tier=1, requester=owner)
        insert_approval(db_session, tier=3, action_type="system_patch", requester=owner)
        resp = gateway_client.get(
            "/api/v1/approvals", headers=headers, params={"tier": 3}
        )
        assert resp.status_code == 200
        items = resp.json()["items"]
        assert len(items) == 1
        assert items[0]["tier"] == 3
        assert items[0]["mfa_required"] is True
        _ = t1


class TestChatAndConversationPersistence:
    def test_chat_reply_and_conversation_roundtrip(
        self, gateway_client: TestClient, db_session: Session
    ) -> None:
        from services.api_gateway.llm import ChatCompletion

        class _FixedLLM:
            def complete(self, messages: list[dict[str, str]]) -> ChatCompletion:
                return ChatCompletion(text="Here is a draft plan.", tokens=9)

        gateway_client.app.state.chat_llm = _FixedLLM()  # type: ignore[attr-defined]
        headers = register_and_login(gateway_client)

        sent = gateway_client.post(
            "/api/v1/chat", headers=headers, json={"message": "plan my week"}
        )
        assert sent.status_code == 200
        chat = sent.json()
        assert chat["reply"] == "Here is a draft plan."
        conversation_id = str(chat["conversation_id"])

        # Seed a conversation + messages directly, then read via the API.
        user_row = db_session.execute(
            Base.metadata.tables["user"].select().limit(1)
        ).fetchone()
        assert user_row is not None
        convo_id = uuid.uuid4()
        db_session.execute(
            Base.metadata.tables["conversation"].insert().values(
                id=convo_id, user_id=user_row.id, title="Planning"
            )
        )
        db_session.execute(
            Base.metadata.tables["conversation_message"].insert().values(
                conversation_id=convo_id,
                role="user",
                content="plan my week",
                channel="ui",
            )
        )
        db_session.execute(
            Base.metadata.tables["conversation_message"].insert().values(
                conversation_id=convo_id,
                role="assistant",
                content="here is a plan",
                channel="ui",
            )
        )
        db_session.commit()

        listing = gateway_client.get("/api/v1/conversations", headers=headers)
        assert listing.status_code == 200
        assert any(c["id"] == str(convo_id) for c in listing.json())

        detail = gateway_client.get(
            f"/api/v1/conversations/{convo_id}", headers=headers
        )
        assert detail.status_code == 200
        body = detail.json()
        assert body["title"] == "Planning"
        assert [m["role"] for m in body["messages"]] == ["user", "assistant"]

        _ = conversation_id

    def test_unknown_conversation_404(self, gateway_client: TestClient) -> None:
        headers = register_and_login(gateway_client)
        resp = gateway_client.get(
            f"/api/v1/conversations/{uuid.uuid4()}", headers=headers
        )
        assert resp.status_code == 404

    def test_health_is_public(self, gateway_client: TestClient) -> None:
        resp = gateway_client.get("/health")
        assert resp.status_code == 200
