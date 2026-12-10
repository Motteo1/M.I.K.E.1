"""Telegram channel wiring (ARCHITECTURE.md §4.2, §3.6).

The bot container holds no database secret. These tests pin the gateway side:
one-time link codes, chat binding, and the Tier 2/3 factor checks that the
internal decide bridge now enforces.
"""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from mike_common.security.service_tokens import ServiceTokenMinter
from services.telegram_bot.security import hash_token
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def _wire_minter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every internal route verifies against the same test minter."""
    monkeypatch.setattr(
        "services.api_gateway.routers.internal._load_minter", lambda: _minter()
    )


def _minter() -> ServiceTokenMinter:
    return ServiceTokenMinter(secret=base64.b64encode(b"x" * 32).decode())


def _headers(minter: ServiceTokenMinter) -> dict[str, str]:
    return {"Authorization": f"Bearer {minter.mint('telegram-bot', 'api-gateway')}"}


def _bind(session: Session, user_id: str, chat_id: int, pin: str | None = None) -> None:
    table = Base.metadata.tables["user"]
    values: dict[str, Any] = {"telegram_chat_id": chat_id}
    if pin is not None:
        values["telegram_pin_hash"] = hash_token(pin, salt=user_id)
    session.execute(
        table.update().where(table.c.id == uuid.UUID(user_id)).values(**values)
    )
    session.commit()


def _insert_approval(session: Session, user_id: str, tier: int = 1) -> str:
    approval_id = str(uuid.uuid4())
    session.execute(
        Base.metadata.tables["approval_request"]
        .insert()
        .values(
            id=uuid.UUID(approval_id),
            requester=uuid.UUID(user_id),
            actor_service="agent-planner",
            action_type="knowledge_add",
            summary="Add note",
            diff="{}",
            risk_level="low",
            risk_score=0.1,
            urgency_score=0.1,
            scope_score=0.1,
            tier=tier,
            tier_reasoning="test",
            context_profile="default_generic",
            expires_at=datetime.now(UTC) + timedelta(days=1),
            mfa_required=tier >= 3,
            status="pending",
            created_at=datetime.now(UTC),
        )
    )
    session.commit()
    return approval_id


def _status(session: Session, approval_id: str) -> str:
    row = session.execute(
        Base.metadata.tables["approval_request"]
        .select()
        .where(Base.metadata.tables["approval_request"].c.id == uuid.UUID(approval_id))
    ).fetchone()
    assert row is not None
    return str(row.status)


# ── link codes ─────────────────────────────────────────────────────────────


def test_link_code_requires_a_login(client: TestClient) -> None:
    resp = client.post("/auth/telegram/link-code")
    assert resp.status_code == 401


def test_link_code_round_trip_binds_the_chat(
    client: TestClient, db_session: Session
) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    code = client.post("/auth/telegram/link-code", headers=headers).json()["code"]

    minter = _minter()
    resp = client.post(
        "/internal/telegram/link",
        json={"chat_id": 4242, "code": code},
        headers=_headers(minter),
    )
    assert resp.status_code == 200, resp.text

    status = client.get("/auth/telegram", headers=headers).json()
    assert status["linked"] is True
    assert status["chat_id"] == 4242


def test_link_code_is_single_use(client: TestClient, db_session: Session) -> None:
    create_user(db_session)
    headers = get_auth_header(client)
    code = client.post("/auth/telegram/link-code", headers=headers).json()["code"]

    first = client.post(
        "/internal/telegram/link",
        json={"chat_id": 1, "code": code},
        headers=_headers(_minter()),
    )
    second = client.post(
        "/internal/telegram/link",
        json={"chat_id": 2, "code": code},
        headers=_headers(_minter()),
    )
    assert first.status_code == 200
    assert second.status_code == 400, "a used code must not bind a second chat"


# ── HMAC boundary ──────────────────────────────────────────────────────────


def test_context_requires_the_service_token(client: TestClient) -> None:
    resp = client.get("/internal/telegram/context", params={"chat_id": 1})
    assert resp.status_code == 401


def test_unknown_chat_is_refused(client: TestClient) -> None:
    resp = client.get(
        "/internal/telegram/context",
        params={"chat_id": 999},
        headers=_headers(_minter()),
    )
    assert resp.status_code == 403


# ── tier factors on the decide bridge ──────────────────────────────────────


def test_tier2_requires_the_pin(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = create_user(db_session)
    _bind(db_session, user["user_id"], 77, pin="1234")
    approval_id = _insert_approval(db_session, user["user_id"], tier=2)
    monkeypatch.setattr(
        "services.api_gateway.routers.internal._load_minter", lambda: _minter()
    )
    headers = _headers(_minter())

    missing = client.post(
        "/internal/approvals/decide",
        json={"chat_id": 77, "request_id": approval_id, "action": "approve"},
        headers=headers,
    )
    assert missing.status_code == 401
    assert missing.json()["detail"] == "pin_required"
    assert _status(db_session, approval_id) == "pending"

    wrong = client.post(
        "/internal/approvals/decide",
        json={
            "chat_id": 77,
            "request_id": approval_id,
            "action": "approve",
            "pin": "0000",
        },
        headers=headers,
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "pin_invalid"

    ok = client.post(
        "/internal/approvals/decide",
        json={
            "chat_id": 77,
            "request_id": approval_id,
            "action": "approve",
            "pin": "1234",
        },
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert _status(db_session, approval_id) == "approved"


def test_tier3_requires_the_password(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = create_user(db_session)
    _bind(db_session, user["user_id"], 88, pin="1234")
    approval_id = _insert_approval(db_session, user["user_id"], tier=3)
    monkeypatch.setattr(
        "services.api_gateway.routers.internal._load_minter", lambda: _minter()
    )
    headers = _headers(_minter())

    no_password = client.post(
        "/internal/approvals/decide",
        json={
            "chat_id": 88,
            "request_id": approval_id,
            "action": "approve",
            "pin": "1234",
        },
        headers=headers,
    )
    assert no_password.status_code == 401
    assert no_password.json()["detail"] == "password_required"

    wrong = client.post(
        "/internal/approvals/decide",
        json={
            "chat_id": 88,
            "request_id": approval_id,
            "action": "approve",
            "pin": "1234",
            "password": "not-the-password",
        },
        headers=headers,
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "password_invalid"

    ok = client.post(
        "/internal/approvals/decide",
        json={
            "chat_id": 88,
            "request_id": approval_id,
            "action": "approve",
            "pin": "1234",
            "password": user["password"],
        },
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert _status(db_session, approval_id) == "approved"


def test_pin_and_quiet_hours_are_persisted(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    _bind(db_session, user["user_id"], 99)
    headers = _headers(_minter())

    assert (
        client.post(
            "/internal/telegram/pin",
            json={"chat_id": 99, "pin": "4321"},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/internal/telegram/quiet",
            json={"chat_id": 99, "start": "23:00", "end": "07:00"},
            headers=headers,
        ).status_code
        == 200
    )

    row = db_session.execute(
        Base.metadata.tables["user"]
        .select()
        .where(Base.metadata.tables["user"].c.id == uuid.UUID(user["user_id"]))
    ).fetchone()
    assert row is not None
    assert row.telegram_pin_hash == hash_token("4321", salt=user["user_id"])
    assert row.quiet_hours_start.strftime("%H:%M") == "23:00"
    assert row.quiet_hours_end.strftime("%H:%M") == "07:00"

    context = client.get(
        "/internal/telegram/context", params={"chat_id": 99}, headers=headers
    ).json()
    assert context["pin_set"] is True
    assert context["quiet_hours"] == {"start": "23:00", "end": "07:00"}
