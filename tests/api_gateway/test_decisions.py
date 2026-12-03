"""P7-T06: gateway surface for Decision Support (ARCHITECTURE §8.6).

``POST /api/v1/decisions`` — on-demand structuring of a decision: JWT-scoped,
four evidence sources, non-directive memo, optional labelled LLM perspective,
Tier 1 ``decision_memo_save`` proposal only. Chat messages containing decision
framing ("should I", "help me decide", "what are my options for") defer to it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def test_decisions_requires_auth(client: TestClient) -> None:
    resp = client.post("/api/v1/decisions", json={"question": "should i buy a laptop"})
    assert resp.status_code in (401, 403), resp.text


def test_decision_returns_memo_and_options(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/decisions",
        headers=get_auth_header(client),
        json={"question": "Help me decide between Postgres vs SQLite"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["session_id"]
    assert len(body["options"]) == 2
    assert "What you already know" in body["memo_md"]
    assert body["saved_kb_id"] is None
    assert body["approval_id"]


def test_decision_rejects_short_question(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/decisions", headers=get_auth_header(client), json={"question": "why"}
    )
    assert resp.status_code == 422, resp.text


def test_chat_decision_framing_defers_to_agent(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/chat",
        headers=get_auth_header(client),
        json={"message": "should I migrate the cache to Postgres"},
    )
    assert resp.status_code == 200, resp.text
    assert "What you already know" in resp.json()["reply"]
