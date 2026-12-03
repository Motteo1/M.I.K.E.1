"""P7-T04: gateway surface for the Reflection Agent (ARCHITECTURE §8.4).

``POST /api/v1/reflection/run?period=day|week`` — manual reflection (JWT
scoped; Tier 0 entry + optional Tier 1 KB-save proposal).
``GET /api/v1/reflection/entries`` — the Principal's own journal entries.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _seed_done_task(db_session: Session, user_id: str, title: str = "Ship notes") -> None:
    db_session.execute(
        Base.metadata.tables["task"].insert().values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            title=title,
            status="done",
            priority=2,
            source="manual",
            completed_at=datetime.now(UTC) - timedelta(hours=2),
        )
    )
    db_session.commit()


def test_reflection_requires_auth(client: TestClient) -> None:
    assert client.post("/api/v1/reflection/run?period=day").status_code in (401, 403)
    assert client.get("/api/v1/reflection/entries").status_code in (401, 403)


def test_day_reflection_returns_entry(client: TestClient, db_session: Session) -> None:
    creds = create_user(db_session)
    _seed_done_task(db_session, creds["user_id"])
    resp = client.post(
        "/api/v1/reflection/run?period=day", headers=get_auth_header(client)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["period"] == "day"
    assert "Today you" in body["content_md"]
    assert body["cited_metrics"]["tasks_completed"] == 1
    assert body["sentiment"] in ("positive", "neutral", "negative")
    assert body["approval_id"]


def test_week_reflection_returns_summary(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/reflection/run?period=week", headers=get_auth_header(client)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["period"] == "week"


def test_invalid_period_is_422(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/reflection/run?period=month", headers=get_auth_header(client)
    )
    assert resp.status_code == 422, resp.text


def test_entries_are_owner_scoped(client: TestClient, db_session: Session) -> None:
    me = create_user(db_session, username="me")
    create_user(db_session, username="other", password="y" * 16)
    headers_other = get_auth_header(client, username="other", password="y" * 16)
    client.post("/api/v1/reflection/run?period=day", headers=headers_other)

    resp = client.get(
        "/api/v1/reflection/entries", headers=get_auth_header(client, username=me["username"])
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["entries"] == []

    resp = client.get("/api/v1/reflection/entries", headers=headers_other)
    assert len(resp.json()["entries"]) == 1


def test_chat_trigger_phrase_returns_the_reflection(
    client: TestClient, db_session: Session
) -> None:
    """§8.4: 'let's wrap up' in chat defers to the reflection agent."""
    create_user(db_session)
    resp = client.post(
        "/api/v1/chat",
        headers=get_auth_header(client),
        json={"message": "ok, let's wrap up for today"},
    )
    assert resp.status_code == 200, resp.text
    reply = resp.json()["reply"]
    assert "Today you" in reply
    assert "Patterns" in reply
