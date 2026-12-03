"""P7-T08 gateway surface: manual weekly review + chat trigger + history."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def test_weekly_review_requires_auth(client: TestClient) -> None:
    resp = client.post("/api/v1/weekly-review/run")
    assert resp.status_code in (401, 403), resp.text


def test_weekly_review_returns_memo(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post("/api/v1/weekly-review/run", headers=get_auth_header(client))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["review_id"]
    assert "Next week's three priorities" in body["content_md"]
    assert body["saved_kb_id"] is None
    assert body["approval_id"]


def test_weekly_review_history_is_listed(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    client.post("/api/v1/weekly-review/run", headers=get_auth_header(client))
    resp = client.get("/api/v1/weekly-review/reviews", headers=get_auth_header(client))
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["reviews"]) == 1


def test_chat_weekly_review_trigger(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/chat",
        headers=get_auth_header(client),
        json={"message": "weekly review"},
    )
    assert resp.status_code == 200, resp.text
    assert "Week at a glance" in resp.json()["reply"]
