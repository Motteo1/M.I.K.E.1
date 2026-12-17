"""P7-T03: gateway surface for the Knowledge Curator (ARCHITECTURE §8.3).

``POST /api/v1/knowledge/curate`` — the Principal's manual weekly run (JWT
scoped). ``auto`` mode (n8n) skips while fewer than 50 new items exist since the
last run. Proposals are approval batches only; nothing is archived or merged.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from collections.abc import Iterator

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


# ── §8.3 duplicates seam pass-through (runtime wires Chroma into the route) ──


@pytest.fixture()
def similarity_client(
    db_session: Session, jwt_mgr: Any
) -> Iterator[TestClient]:
    """Gateway app with the curation similarity seam injected (as runtime.py does)."""
    from services.api_gateway.main import create_app

    def _pair_first_two(group: list[dict[str, Any]]) -> list[tuple[str, str, float]]:
        # Deterministic stand-in for the Chroma centroid seam: the first
        # same-type pair scores as a near-duplicate.
        if len(group) >= 2:
            return [(str(group[0]["id"]), str(group[1]["id"]), 0.97)]
        return []

    app = create_app(
        db_session_factory=lambda: db_session,
        jwt_manager=jwt_mgr,
        curation_similarity_fn=_pair_first_two,
    )
    with TestClient(app) as c:
        yield c


def _seed_reference_item(db_session: Session, user_id: str, title: str) -> None:
    domain_id = uuid.uuid4()
    db_session.execute(
        Base.metadata.tables["knowledge_domain"].insert().values(
            id=domain_id, user_id=uuid.UUID(user_id), path=f"/kb/{title}", name="kb"
        )
    )
    db_session.execute(
        Base.metadata.tables["knowledge_item"].insert().values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            domain_id=domain_id,
            path=f"/kb/{title}.md",
            file_hash="c" * 64,
            title=title,
            type="reference",
            tags=[],
            format="md",
            source="upload",
            status="active",
        )
    )
    db_session.commit()


def test_curate_uses_the_injected_similarity_seam(
    similarity_client: TestClient, db_session: Session
) -> None:
    creds = create_user(db_session)
    _seed_reference_item(db_session, creds["user_id"], "Pricing notes")
    _seed_reference_item(db_session, creds["user_id"], "Pricing notes v2")

    resp = similarity_client.post(
        "/api/v1/knowledge/curate",
        headers=get_auth_header(similarity_client),
        json={"file_exists": True},
    )
    assert resp.status_code == 200, resp.text
    duplicates = resp.json()["detectors"]["duplicates"]
    assert len(duplicates) == 1
    assert duplicates[0]["similarity"] == 0.97
    assert any(
        batch["detector"] == "duplicates"
        for batch in resp.json()["batches_created"]
    )


def test_curate_without_seam_reports_no_duplicates(
    client: TestClient, db_session: Session
) -> None:
    """No seam (Chroma unreachable / tests) → duplicates stay empty, other
    detectors keep working (§8.3 offline contract)."""
    creds = create_user(db_session)
    _seed_reference_item(db_session, creds["user_id"], "Pricing notes")
    _seed_reference_item(db_session, creds["user_id"], "Pricing notes v2")

    resp = client.post(
        "/api/v1/knowledge/curate",
        headers=get_auth_header(client),
        json={"file_exists": True},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["detectors"]["duplicates"] == []
