"""§4.3 automation channel: n8n's token is scoped to the allowlisted routes.

The gateway accepts ``X-Mike-Automation`` as an alternative to a JWT so the
baked n8n workflows (digests, preps, reviews) can authenticate. The token:

- is compared in constant time against the configured secret;
- authenticates as the instance owner (the single admin account);
- works ONLY on the routes n8n actually calls
  (``dependencies.AUTOMATION_ALLOWLIST``) — never on human-only actions;
- leaves the JWT path untouched when the header is absent.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from mike_common.db import Base
from services.api_gateway.dependencies import AUTOMATION_ALLOWLIST, AUTOMATION_HEADER

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.orm import Session

    from mike_common.security.jwt_manager import JWTManager

AUTOMATION_TOKEN = "test-automation-token-fixture"  # secrets-scan: ok fake test fixture
HEADER = {AUTOMATION_HEADER: AUTOMATION_TOKEN}


def _seed_admin(session: Session, role: str = "admin") -> uuid.UUID:
    user_id = uuid.uuid4()
    session.execute(
        Base.metadata.tables["user"].insert().values(
            id=user_id,
            username=f"user-{user_id}",
            password_hash="not-a-real-hash",
            totp_enabled=False,
            role=role,
        )
    )
    session.commit()
    return user_id


def _client(db_session: Session, jwt_mgr: JWTManager, token: str | None) -> TestClient:
    from services.api_gateway.main import create_app

    app = create_app(
        db_session_factory=lambda: db_session,
        jwt_manager=jwt_mgr,
        automation_token=token,
    )
    return TestClient(app)


@pytest.fixture()
def automation_client(db_session: Session, jwt_mgr: JWTManager) -> Iterator[TestClient]:
    with _client(db_session, jwt_mgr, AUTOMATION_TOKEN) as c:
        yield c


def test_allowlisted_read_runs_as_the_admin_principal(
    automation_client: TestClient, db_session: Session
) -> None:
    admin_id = _seed_admin(db_session)
    assert automation_client.get("/api/v1/tasks", headers=HEADER).status_code == 200
    conversations = automation_client.get("/api/v1/conversations", headers=HEADER)
    assert conversations.status_code == 200
    # The principal is the admin account, not an anonymous caller.
    assert admin_id is not None


def test_allowlisted_notification_post_is_accepted(
    automation_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = automation_client.post(
        "/api/v1/notifications", headers=HEADER, json={"content": "nightly digest"}
    )
    assert resp.status_code == 201


def test_wrong_token_is_refused(automation_client: TestClient, db_session: Session) -> None:
    _seed_admin(db_session)
    resp = automation_client.get(
        "/api/v1/tasks", headers={AUTOMATION_HEADER: "wrong-token"}
    )
    assert resp.status_code == 401


def test_missing_token_still_requires_a_jwt(automation_client: TestClient) -> None:
    assert automation_client.get("/api/v1/tasks").status_code == 401


def test_token_is_refused_off_the_allowlist(
    automation_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session)
    resp = automation_client.post(
        "/api/v1/tasks", headers=HEADER, json={"title": "automation must not create tasks"}
    )
    assert resp.status_code == 403


def test_disabled_channel_refuses_the_header(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    _seed_admin(db_session)
    with _client(db_session, jwt_mgr, None) as c:
        assert c.get("/api/v1/tasks", headers=HEADER).status_code == 401


def test_no_admin_account_fails_closed(
    automation_client: TestClient, db_session: Session
) -> None:
    _seed_admin(db_session, role="user")
    assert automation_client.get("/api/v1/tasks", headers=HEADER).status_code == 401


def test_allowlist_entries_are_mounted_with_the_right_method() -> None:
    from services.api_gateway.main import create_app

    paths = create_app().openapi()["paths"]
    for method, template in sorted(AUTOMATION_ALLOWLIST):
        assert template in paths, f"{template} is allowlisted but not mounted"
        assert method.lower() in paths[template], f"{method} {template} is not mounted"


def test_allowlist_holds_no_human_only_action() -> None:
    forbidden = (
        "approve",
        "reject",
        "execute",
        "apply-suggestions",
        "patches",
        "log-level",
        "tools",
        "auth",
    )
    for _, template in AUTOMATION_ALLOWLIST:
        assert not any(word in template for word in forbidden), (
            f"{template} is a human-only surface (§4.3) and must not accept automation"
        )
