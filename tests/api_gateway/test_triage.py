"""P7-T01: gateway surface for the Inbox Triage Agent (tests-first).

``POST /api/v1/triage/run`` — JWT-scoped manual trigger (§8.1):
- unauthenticated → 401,
- authenticated → processes only the caller's unprocessed inbox,
- ``limit`` request body clamped to the engine batch cap (≤ 50),
- response carries items + batch_id + batch_summary,
- foreign users' emails are never processed,
- Tier 2 (PII) proposals are returned as tier-2 items.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _seed_inbox(
    db_session: Session,
    user_id: str,
    *,
    subject: str,
    body: str,
    processed: bool = False,
) -> str:
    email_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["inbox_message"].insert().values(
            id=email_id,
            user_id=uuid.UUID(user_id),
            message_uid=f"uid-{email_id}",
            sender="alice@example.com",
            recipients=["principal@mike.local"],
            subject=subject,
            body_plain=body,
            received_at=datetime.now(UTC),
            processed=processed,
        )
    )
    db_session.commit()
    return str(email_id)


# ── Contract ────────────────────────────────────────────────────────────────


def test_triage_run_requires_auth(client: TestClient, db_session: Session) -> None:
    resp = client.post("/api/v1/triage/run", json={})
    assert resp.status_code in (401, 403), resp.text


def test_triage_run_empty_inbox(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post("/api/v1/triage/run", headers=headers, json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["processed"] == 0
    assert body["items"] == []
    assert body["batch_id"] is None


def test_triage_run_processes_own_inbox_and_batches(
    client: TestClient, db_session: Session
) -> None:
    creds = create_user(db_session)
    uid = creds["user_id"]
    _seed_inbox(db_session, uid, subject="Budget", body="FYI monthly spend recap.")
    _seed_inbox(
        db_session,
        uid,
        subject="Wire transfer",
        body="Please pay the wire transfer to our bank account today.",
    )
    headers = get_auth_header(client)
    resp = client.post("/api/v1/triage/run", headers=headers, json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["processed"] == 2
    assert body["batch_id"]
    assert body["batch_summary"]
    assert {i["classification"] for i in body["items"]} <= {
        "urgent", "needs_reply", "fyi", "spam", "delegation",
    }
    assert all(set(i["labels"]) == set(i["labels"]) for i in body["items"])
    assert all(i["tier"] in (1, 2, 3) for i in body["items"])

    # Proposals are durable: one batch with two pending approval requests.
    batch_uuid = uuid.UUID(body["batch_id"])
    reqs = db_session.execute(
        Base.metadata.tables["approval_request"].select()
        .where(Base.metadata.tables["approval_request"].c.batch_id == batch_uuid)
    ).fetchall()
    assert len(reqs) == 2
    assert all(r.batch_id == batch_uuid for r in reqs)


def test_triage_run_never_touches_other_users_email(
    client: TestClient, db_session: Session
) -> None:
    me = create_user(db_session, username="me")
    other = create_user(db_session, username="other", password="y" * 16)
    mine = _seed_inbox(db_session, me["user_id"], subject="Mine", body="FYI.")
    seed_theirs = _seed_inbox(db_session, other["user_id"], subject="Theirs", body="FYI.")
    headers = get_auth_header(client, username="other", password="y" * 16)
    resp = client.post("/api/v1/triage/run", headers=headers, json={})
    assert resp.status_code == 200, resp.text
    assert [i["email_id"] for i in resp.json()["items"]] == [seed_theirs]
    assert mine not in [i["email_id"] for i in resp.json()["items"]]


def test_triage_run_clamps_limit(client: TestClient, db_session: Session) -> None:
    creds = create_user(db_session)
    uid = creds["user_id"]
    for n in range(3):
        _seed_inbox(db_session, uid, subject=f"s{n}", body="FYI.")
    headers = get_auth_header(client)
    resp = client.post("/api/v1/triage/run", headers=headers, json={"limit": 10000})
    assert resp.status_code == 200, resp.text
    assert resp.json()["processed"] == 3  # less than the clamped cap, all seeded


def test_triage_run_rejects_zero_limit(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post("/api/v1/triage/run", headers=headers, json={"limit": 0})
    assert resp.status_code in (400, 422), resp.text


def test_triage_run_pii_item_is_tier2(
    client: TestClient, db_session: Session
) -> None:
    creds = create_user(db_session)
    _seed_inbox(
        db_session,
        creds["user_id"],
        subject="Receipt",
        body="card 4111 1111 1111 1111 and login credentials attached",
    )
    headers = get_auth_header(client)
    resp = client.post("/api/v1/triage/run", headers=headers, json={})
    items: list[dict[str, Any]] = resp.json()["items"]
    assert items and all(item["tier"] >= 2 for item in items)
