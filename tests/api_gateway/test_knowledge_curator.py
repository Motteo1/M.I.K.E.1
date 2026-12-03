"""P7-T03: gateway surface for the Knowledge Curator (ARCHITECTURE §8.3).

``POST /api/v1/knowledge/curate`` — the Principal's manual weekly run (JWT
scoped). ``auto`` mode (n8n) skips while fewer than 50 new items exist since the
last run. Proposals are approval batches only; nothing is archived or merged.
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


def _seed_stale_item(db_session: Session, user_id: str) -> None:
    domain_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["knowledge_domain"].insert().values(
            id=domain_id, user_id=uuid.UUID(user_id), path=f"/kb/{user_id[:6]}", name="kb"
        )
    )
    now = datetime.now(UTC)
    db_session.execute(
        Base.metadata.tables["knowledge_item"].insert().values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            domain_id=domain_id,
            path="/kb/old.md",
            file_hash="b" * 64,
            title="Old notes",
            type="reference",
            tags=[],
            format="md",
            source="upload",
            status="active",
            created_at=now - timedelta(days=400),
            last_accessed_at=now - timedelta(days=200),
        )
    )
    db_session.commit()


def test_curate_requires_auth(client: TestClient) -> None:
    resp = client.post("/api/v1/knowledge/curate", json={})
    assert resp.status_code in (401, 403), resp.text


def test_curate_returns_weekly_report(client: TestClient, db_session: Session) -> None:
    creds = create_user(db_session)
    _seed_stale_item(db_session, creds["user_id"])
    resp = client.post(
        "/api/v1/knowledge/curate",
        headers=get_auth_header(client),
        json={"file_exists": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body["detectors"]) == {"duplicates", "stale", "orphans", "gaps"}
    assert len(body["detectors"]["stale"]) == 1
    assert body["summary_md"]
    assert body["batches_created"][0]["detector"] == "stale"


def test_auto_mode_skips_below_fifty_new_items(
    client: TestClient, db_session: Session
) -> None:
    create_user(db_session)
    resp = client.post(
        "/api/v1/knowledge/curate", headers=get_auth_header(client), json={"auto": True}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["skipped"] is True
    assert body["reason"] == "insufficient_new_items"
    assert body["batches_created"] == []


def test_curate_never_touches_other_users_items(
    client: TestClient, db_session: Session
) -> None:
    me = create_user(db_session, username="me")
    other = create_user(db_session, username="other", password="y" * 16)
    _seed_stale_item(db_session, other["user_id"])
    resp = client.post(
        "/api/v1/knowledge/curate",
        headers=get_auth_header(client, username=me["username"]),
        json={"file_exists": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["detectors"]["stale"] == []
