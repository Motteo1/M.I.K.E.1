"""P2-T05: API Gateway — Chat router and conversation memory."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient


class TestChat:
    def test_chat_requires_auth(self, client: TestClient) -> None:
        resp = client.post("/api/v1/chat", json={"message": "hello"})
        assert resp.status_code == 401

    def test_chat_returns_response(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(
            "/api/v1/chat",
            json={"message": "What's the weather?"},
            headers=headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "reply" in data
        assert "conversation_id" in data


class TestConversations:
    def test_list_conversations(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get("/api/v1/conversations", headers=headers)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_conversation_detail_not_found(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get("/api/v1/conversations/00000000-0000-0000-0000-000000000000", headers=headers)
        assert resp.status_code == 404

    def test_chat_with_existing_conversation(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.post(
            "/api/v1/chat",
            json={"message": "hello", "conversation_id": str(uuid.uuid4())},
            headers=headers,
        )
        assert resp.status_code == 200

    def test_list_is_scoped_to_the_current_user(
        self, client: TestClient, db_session: object
    ) -> None:
        from mike_common.db import Base

        alice = create_user(db_session, username="alice")  # type: ignore[arg-type]
        bob = create_user(db_session, username="bob")  # type: ignore[arg-type]
        table = Base.metadata.tables["conversation"]
        alice_convo = uuid.uuid4()
        bob_convo = uuid.uuid4()
        db_session.execute(  # type: ignore[attr-defined]
            table.insert().values(
                id=alice_convo, user_id=uuid.UUID(alice["user_id"]), title="alice chat"
            )
        )
        db_session.execute(  # type: ignore[attr-defined]
            table.insert().values(
                id=bob_convo, user_id=uuid.UUID(bob["user_id"]), title="bob chat"
            )
        )
        db_session.commit()  # type: ignore[attr-defined]

        headers = get_auth_header(client, username="alice")
        listing = client.get("/api/v1/conversations", headers=headers)
        assert listing.status_code == 200
        ids = {c["id"] for c in listing.json()}
        assert str(alice_convo) in ids
        assert str(bob_convo) not in ids, "one user's conversations must never leak"

        foreign = client.get(f"/api/v1/conversations/{bob_convo}", headers=headers)
        assert foreign.status_code == 404
        own = client.get(f"/api/v1/conversations/{alice_convo}", headers=headers)
        assert own.status_code == 200
