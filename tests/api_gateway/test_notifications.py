"""``POST /api/v1/notifications`` — where n8n delivers notifications.

Ten n8n workflows used to POST ``{"content": ...}`` to ``/api/v1/chat``, whose
body requires ``message`` (422), and whose purpose is conversation with the
LLM, not delivery. This endpoint is the delivery path: it queues a Telegram
outbox row for the instance owner (the automation principal) or the JWT
caller; the telegram worker flushes it (``telegram_bot.reminders_outbox``).
"""
from __future__ import annotations

import glob
import json
import os
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient

from mike_common.db import Base
from services.api_gateway.dependencies import AUTOMATION_ALLOWLIST, AUTOMATION_HEADER
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from mike_common.security.jwt_manager import JWTManager

TOKEN = "test-automation-token-fixture"  # secrets-scan: ok fake test fixture
AUTO = {AUTOMATION_HEADER: TOKEN}
WORKFLOWS = os.path.join(os.path.dirname(__file__), "..", "..", "docker", "n8n", "workflows")


def _admin(session: Session, chat_id: int | None = 555) -> uuid.UUID:
    user_id = uuid.uuid4()
    session.execute(
        Base.metadata.tables["user"].insert().values(
            id=user_id,
            username=f"owner-{user_id}",
            password_hash="not-a-real-hash",
            totp_enabled=False,
            role="admin",
            telegram_chat_id=chat_id,
        )
    )
    session.commit()
    return user_id


def _app(db_session: Session, jwt_mgr: JWTManager) -> TestClient:
    from services.api_gateway.main import create_app

    return TestClient(
        create_app(
            db_session_factory=lambda: db_session,
            jwt_manager=jwt_mgr,
            automation_token=TOKEN,
        )
    )


def _outbox(session: Session) -> list[Any]:
    return list(session.execute(Base.metadata.tables["outbox_message"].select()))


def test_route_is_on_the_automation_allowlist() -> None:
    assert ("POST", "/api/v1/notifications") in AUTOMATION_ALLOWLIST


def test_automation_notification_is_queued_for_the_owners_telegram(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    owner = _admin(db_session, chat_id=555)
    resp = _app(db_session, jwt_mgr).post(
        "/api/v1/notifications",
        json={"content": "Daily digest: 3 tasks due", "title": "Task digest", "kind": "digest"},
        headers=AUTO,
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "queued" and body["delivery"] == "telegram"
    (row,) = _outbox(db_session)
    assert str(row.id) == body["id"]
    assert row.user_id == owner
    assert row.recipient == "telegram:555"
    assert row.status == "pending" and row.attempts == 0
    assert row.body == "Daily digest: 3 tasks due"
    assert row.subject == "[Digest] Task digest"


def test_notification_is_kept_even_when_telegram_is_not_linked(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    owner = _admin(db_session, chat_id=None)
    resp = _app(db_session, jwt_mgr).post(
        "/api/v1/notifications", json={"content": "hello"}, headers=AUTO
    )
    assert resp.status_code == 201
    assert resp.json()["delivery"] == "unlinked"
    (row,) = _outbox(db_session)
    assert row.recipient == f"telegram-user:{owner}"  # durable; flushes once linked
    assert row.subject == "[Info] Notification"


def test_jwt_caller_is_scoped_to_their_own_account(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    resp = client.post("/api/v1/notifications", json={"content": "mine"}, headers=headers)
    assert resp.status_code == 201
    (row,) = _outbox(db_session)
    assert str(row.user_id) == user["user_id"]


def test_unauthenticated_requests_are_refused(client: TestClient) -> None:
    assert client.post("/api/v1/notifications", json={"content": "x"}).status_code in (401, 403)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"content": ""},
        {"content": "   "},
        {"content": "x" * 4001},
        {"content": "ok", "kind": "bogus"},
        {"content": "ok", "title": "t" * 201},
    ],
)
def test_invalid_payloads_are_422_and_queue_nothing(
    db_session: Session, jwt_mgr: JWTManager, payload: dict[str, Any]
) -> None:
    _admin(db_session)
    resp = _app(db_session, jwt_mgr).post("/api/v1/notifications", json=payload, headers=AUTO)
    assert resp.status_code == 422
    assert _outbox(db_session) == []


def test_list_content_from_a_workflow_expression_is_joined(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    """calendar-reminders sends ``$json.reminders`` (a list), not a string."""
    _admin(db_session)
    resp = _app(db_session, jwt_mgr).post(
        "/api/v1/notifications",
        json={"content": ["Standup in 15 min", "Dentist in 60 min"]},
        headers=AUTO,
    )
    assert resp.status_code == 201
    assert _outbox(db_session)[0].body == "Standup in 15 min\nDentist in 60 min"


def test_nul_bytes_are_stripped_because_postgres_rejects_them(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    _admin(db_session)
    resp = _app(db_session, jwt_mgr).post(
        "/api/v1/notifications", json={"content": "a\u0000b"}, headers=AUTO
    )
    assert resp.status_code == 201
    assert _outbox(db_session)[0].body == "ab"


def test_queueing_is_audited_without_copying_the_message(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    _admin(db_session)
    secret_text = "private digest body"
    resp = _app(db_session, jwt_mgr).post(
        "/api/v1/notifications", json={"content": secret_text, "kind": "alert"}, headers=AUTO
    )
    audit = Base.metadata.tables["audit_log"]
    rows = [r for r in db_session.execute(audit.select()) if r.action == "notification.queued"]
    assert len(rows) == 1
    assert rows[0].result == "success"
    assert resp.json()["id"] in rows[0].target
    dumped = json.dumps(dict(rows[0]._mapping), default=str)
    assert "alert" in dumped
    assert secret_text not in dumped


# ── workflow <-> gateway contract (the check that would have caught the 422) ──


def _load(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        loaded: dict[str, Any] = json.load(handle)
    return loaded


def _notification_nodes() -> list[tuple[str, str, dict[str, Any]]]:
    found = []
    for path in sorted(glob.glob(os.path.join(WORKFLOWS, "*.json"))):
        for node in _load(path)["nodes"]:
            params = node.get("parameters", {})
            if str(params.get("url", "")).endswith("/api/v1/notifications"):
                found.append((os.path.basename(path), node["name"], params))
    return found


def test_the_ten_notifying_workflows_target_notifications_not_chat() -> None:
    names = {wf for wf, _n, _p in _notification_nodes()}
    assert len(names) == 10, sorted(names)
    for path in glob.glob(os.path.join(WORKFLOWS, "*.json")):
        for node in _load(path)["nodes"]:
            url = str(node.get("parameters", {}).get("url", ""))
            assert not url.endswith("/api/v1/chat"), f"{os.path.basename(path)} still posts to chat"


def test_every_workflow_notification_body_is_accepted_by_the_real_endpoint(
    db_session: Session, jwt_mgr: JWTManager
) -> None:
    _admin(db_session)
    app = _app(db_session, jwt_mgr)
    nodes = _notification_nodes()
    assert nodes
    for workflow, name, params in nodes:
        body = {p["name"]: "sample text" for p in params["bodyParameters"]["parameters"]}
        assert "content" in body, f"{workflow}:{name} sends no content"
        resp = app.post("/api/v1/notifications", json=body, headers=AUTO)
        assert resp.status_code == 201, f"{workflow}:{name} -> {resp.status_code} {resp.text}"


def test_automation_has_no_route_to_the_llm_chat(db_session: Session, jwt_mgr: JWTManager) -> None:
    """n8n delivers notifications; it must not be able to converse with the model."""
    assert ("POST", "/api/v1/chat") not in AUTOMATION_ALLOWLIST
    _admin(db_session)
    resp = _app(db_session, jwt_mgr).post("/api/v1/chat", json={"message": "hi"}, headers=AUTO)
    assert resp.status_code == 403
