"""GET /api/v1/tool-recommendations contracts (RED first).

The recommendation surface is read-only by design: it mines the caller's
own signals (interests, searches, tasks) and returns suggestion data —
it can never start a job, and it never recommends a tool the user already
registered.
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

from fastapi.testclient import TestClient

from mike_common.db import Base
from services.api_gateway.main import create_app
from services.api_gateway.routers.recommender import recommendations_router
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session

    from mike_common.security.jwt_manager import JWTManager


def _client(
    db_session: Session, jwt_mgr: JWTManager, llm_fn: Any = None
) -> Iterator[TestClient]:
    app = create_app(
        db_session_factory=lambda: db_session,
        jwt_manager=jwt_mgr,
        tool_llm_fn=llm_fn,
    )
    with TestClient(app) as client:
        yield client


def _seed_interest(db_session: Session, user_id: str, keyword: str, weight: float) -> None:
    from datetime import UTC, datetime

    db_session.execute(
        Base.metadata.tables["interest_keyword"].insert().values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            keyword=keyword,
            weight=weight,
            source="manual",
            created_at=datetime.now(UTC),
        )
    )
    db_session.commit()


def _seed_search(db_session: Session, user_id: str, query_text: str) -> None:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    db_session.execute(
        Base.metadata.tables["search_query"].insert().values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            query_text=query_text,
            sources=["newsapi"],
            schedule="manual",
            relevance_threshold=0.5,
            active=True,
            created_at=now,
            updated_at=now,
        )
    )
    db_session.commit()


def _seed_tool(db_session: Session, user_id: str, name: str, slug: str) -> None:
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    db_session.execute(
        Base.metadata.tables["registered_tool"].insert().values(
            id=uuid.uuid4(),
            user_id=uuid.UUID(user_id),
            name=name,
            project_slug=slug,
            repository_url=f"/mike/data/tools/{slug}",
            container_name=f"{slug}-tool",
            network="backend",
            status="running",
            risk_exposure={},
            volumes_mounted=[],
            ports_exposed=[],
            internet_required=False,
            created_at=now,
            updated_at=now,
        )
    )
    db_session.commit()


def _payload(items: list[dict[str, Any]]) -> str:
    return json.dumps(items)


def _suggest(name: str, *, evidence: list[str], score: float) -> dict[str, Any]:
    return {
        "name": name,
        "command": f"Build a {name.lower()}",
        "why": "matches your saved signals",
        "evidence": evidence,
        "score": score,
    }


def test_requires_auth(db_session: Session, jwt_mgr: JWTManager) -> None:
    app_client = next(_client(db_session, jwt_mgr))
    try:
        resp = app_client.get("/api/v1/tool-recommendations")
        assert resp.status_code == 401
    finally:
        app_client.close()


def test_llm_engine_returns_shaped_suggestions(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    user = create_user(db_session, username="recco", password="y" * 16)
    _seed_interest(db_session, user["user_id"], "hiking", 0.9)
    _seed_search(db_session, user["user_id"], "hiking routes")

    payload = _payload(
        [
            _suggest(
                "Trail Planner",
                evidence=["interest: hiking (0.90)", "search: hiking routes"],
                score=0.87,
            )
        ]
    )
    client = next(_client(db_session, jwt_mgr, llm_fn=lambda _p: payload))
    try:
        headers = get_auth_header(client, "recco", "y" * 16)
        resp = client.get("/api/v1/tool-recommendations", headers=headers)
    finally:
        client.close()

    assert resp.status_code == 200
    body = resp.json()
    assert body["engine"] == "llm"
    assert body["items"], "at least one suggestion expected"
    item = body["items"][0]
    assert set(item) == {"name", "command", "why", "evidence", "score", "scope"}
    assert item["evidence"], "every suggestion must cite its signals"
    assert 0.0 <= item["score"] <= 1.0


def test_never_recommends_registered_tools(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    user = create_user(db_session, username="recco2", password="z" * 16)
    _seed_interest(db_session, user["user_id"], "hiking", 0.9)
    _seed_tool(db_session, user["user_id"], "Hiking Pro", "hiking-pro")

    payload = _payload(
        [
            _suggest("Hiking Pro", evidence=["interest: hiking"], score=0.95),
            _suggest("Route Notes", evidence=["interest: hiking"], score=0.7),
        ]
    )
    client = next(_client(db_session, jwt_mgr, llm_fn=lambda _p: payload))
    try:
        headers = get_auth_header(client, "recco2", "z" * 16)
        resp = client.get("/api/v1/tool-recommendations", headers=headers)
    finally:
        client.close()

    assert resp.status_code == 200
    names = [i["name"] for i in resp.json()["items"]]
    assert "Hiking Pro" not in names, "registered tools must be deduped"
    assert "Route Notes" in names


def test_heuristic_engine_without_llm(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    user = create_user(db_session, username="recco3", password="w" * 16)
    _seed_interest(db_session, user["user_id"], "espresso", 0.8)
    _seed_search(db_session, user["user_id"], "espresso recipes")

    client = next(_client(db_session, jwt_mgr, llm_fn=None))
    try:
        headers = get_auth_header(client, "recco3", "w" * 16)
        resp = client.get("/api/v1/tool-recommendations", headers=headers)
    finally:
        client.close()

    assert resp.status_code == 200
    body = resp.json()
    assert body["engine"] == "heuristic"
    assert body["items"], "signals alone must yield suggestions offline"
    for item in body["items"]:
        assert item["evidence"]
        assert 0.0 <= item["score"] <= 1.0


def test_scoped_to_the_calling_user(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    other = create_user(db_session, username="someone-else", password="v" * 16)
    _seed_interest(db_session, other["user_id"], "astronomy", 0.95)
    _seed_search(db_session, other["user_id"], "telescope reviews")

    create_user(db_session, username="signalless", password="u" * 16)
    client = next(_client(db_session, jwt_mgr, llm_fn=None))
    try:
        headers = get_auth_header(client, "signalless", "u" * 16)
        resp = client.get("/api/v1/tool-recommendations", headers=headers)
    finally:
        client.close()

    assert resp.status_code == 200
    assert resp.json()["items"] == [], "another user's signals must never leak"


def test_router_is_read_only() -> None:
    """Suggestion data only: the router may expose GET and nothing else."""
    for route in recommendations_router.routes:
        methods = set(getattr(route, "methods", set()) or set())
        assert methods <= {"GET", "HEAD"}, f"mutating method on {route}"
    assert recommendations_router.prefix == "/api/v1/tool-recommendations"


def test_limit_is_clamped(db_session: Session, jwt_mgr: JWTManager) -> None:
    user = create_user(db_session, username="recco4", password="t" * 16)
    _seed_interest(db_session, user["user_id"], "hiking", 0.9)

    payload = _payload(
        [
            _suggest(f"Candidate {i:02d}", evidence=["interest: hiking"], score=0.5)
            for i in range(9)
        ]
    )
    client = next(_client(db_session, jwt_mgr, llm_fn=lambda _p: payload))
    try:
        headers = get_auth_header(client, "recco4", "t" * 16)
        resp = client.get(
            "/api/v1/tool-recommendations?limit=100", headers=headers
        )
        assert resp.status_code == 200
        assert len(resp.json()["items"]) <= 10, "limit clamps at 10"
        resp_default = client.get("/api/v1/tool-recommendations", headers=headers)
        assert resp_default.status_code == 200
        assert len(resp_default.json()["items"]) <= 5, "default cap is 5"
    finally:
        client.close()
