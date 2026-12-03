"""P7-T02: gateway surface for the Meeting Prep Agent (ARCHITECTURE §8.2).

``POST /api/v1/meetings/{event_id}/brief`` — the Principal's manual
"prep me for this meeting" (JWT-scoped, ownership-enforced: 404 for unknown AND
foreign events). ``POST /api/v1/meetings/prep/run`` — run the 4-hour window scan
for the caller. Briefings are read-only (Tier 0); nothing is sent.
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


def _seed_event(db_session: Session, user_id: str, *, title: str) -> str:
    account_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["calendar_account"].insert().values(
            id=account_id,
            user_id=uuid.UUID(user_id),
            provider="local",
            account_label="primary",
        )
    )
    event_id = uuid.uuid4()
    start = datetime.now(UTC) + timedelta(hours=2)
    db_session.execute(
        Base.metadata.tables["calendar_event"].insert().values(
            id=event_id,
            user_id=uuid.UUID(user_id),
            account_id=account_id,
            title=title,
            start_time=start,
            end_time=start + timedelta(hours=1),
            attendees=[{"name": "Alice Chen", "email": "alice@example.com"}],
            status="confirmed",
            source="local",
        )
    )
    db_session.commit()
    return str(event_id)


def test_brief_requires_auth(client: TestClient) -> None:
    resp = client.post(f"/api/v1/meetings/{uuid.uuid4()}/brief")
    assert resp.status_code in (401, 403), resp.text


def test_brief_returns_markdown_and_structured_refs(
    client: TestClient, db_session: Session
) -> None:
    creds = create_user(db_session)
    event_id = _seed_event(db_session, creds["user_id"], title="Roadmap review")
    resp = client.post(
        f"/api/v1/meetings/{event_id}/brief", headers=get_auth_header(client)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["event_id"] == event_id
    assert body["briefing_md"].startswith("###")
    assert {"attendees", "kb_refs", "conversation_refs", "email_refs", "task_refs"} <= set(body)


def test_brief_unknown_event_is_404(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    resp = client.post(
        f"/api/v1/meetings/{uuid.uuid4()}/brief", headers=get_auth_header(client)
    )
    assert resp.status_code == 404, resp.text


def test_brief_foreign_event_is_404_not_403(client: TestClient, db_session: Session) -> None:
    me = create_user(db_session, username="me")
    other = create_user(db_session, username="other", password="y" * 16)
    event_id = _seed_event(db_session, other["user_id"], title="Private event")
    resp = client.post(
        f"/api/v1/meetings/{event_id}/brief",
        headers=get_auth_header(client, username="other", password="y" * 16),
    )
    assert resp.status_code == 200, resp.text

    # My own session must not see their event.
    resp = client.post(
        f"/api/v1/meetings/{event_id}/brief",
        headers=get_auth_header(client, username=me["username"]),
    )
    assert resp.status_code == 404, resp.text


def test_prep_run_scans_window(client: TestClient, db_session: Session) -> None:
    creds = create_user(db_session)
    _seed_event(db_session, creds["user_id"], title="Weekly sync")
    resp = client.post(
        "/api/v1/meetings/prep/run", headers=get_auth_header(client), json={}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["generated"] == 1
    assert body["briefs"][0]["event_id"]


def test_prep_run_clamps_window(client: TestClient, db_session: Session) -> None:
    creds = create_user(db_session)
    _seed_event(db_session, creds["user_id"], title="Weekly sync")
    resp = client.post(
        "/api/v1/meetings/prep/run",
        headers=get_auth_header(client),
        json={"window_hours": 1000},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["generated"] == 1
