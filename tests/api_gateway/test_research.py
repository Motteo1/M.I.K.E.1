"""P7-T05: gateway surface for the Research Agent (ARCHITECTURE §8.5).

``POST /api/v1/research`` — on-demand research (never a cron): JWT-scoped,
returns the memo + session id, proposes the KB save at Tier 1 and never saves.
Chat messages that begin with "research"/"investigate"/"look into" defer to the
agent (keyword heuristic, no LLM classifier in the chat path).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def test_research_requires_auth(client: TestClient) -> None:
    resp = client.post("/api/v1/research", json={"question": "how do rust clis work"})
    assert resp.status_code in (401, 403), resp.text


def test_research_returns_memo_and_session(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/research",
        headers=get_auth_header(client),
        json={"question": "How do Rust CLIs handle argument parsing?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["session_id"]
    assert body["question"] == "How do Rust CLIs handle argument parsing?"
    assert "Question restated" in body["memo_md"]
    assert body["offline"] is True  # no search seam wired in tests
    assert body["approval_id"]
    assert body["saved_kb_id"] is None


def test_research_rejects_too_short_question(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/research", headers=get_auth_header(client), json={"question": "why"}
    )
    assert resp.status_code == 422, resp.text


def test_chat_prefix_defers_to_research(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/chat",
        headers=get_auth_header(client),
        json={"message": "research the Rust CLI ecosystem"},
    )
    assert resp.status_code == 200, resp.text
    assert "Question restated" in resp.json()["reply"]
