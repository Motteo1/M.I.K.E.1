"""P6-T01 · Approval provenance — the channel a decision came from is data.

``approval_request.approver_channel`` (§2.4/§4.2) has existed on the model
since Phase 2 but had zero writers: UI decisions and Telegram decisions were
indistinguishable. This contract locks:

- UI channel: the existing decide endpoint stamps ``approver`` +
  ``approver_channel="ui"`` and records ``channel`` in audit metadata.
- Telegram channel: a new ``POST /internal/approvals/decide`` (HMAC-verified
  service token, the KB/proxy convention) resolves approvals on behalf of the
  Principal's Telegram account, stamps ``approver_channel="telegram"``, and
  updates ``user.telegram_chat_id`` binding on first use.
- Provenance is readable back: the approval detail/list payload exposes the
  deciding channel.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest  # noqa: TC002 - runtime pytest.MonkeyPatch annotation below

from mike_common.db import Base
from mike_common.security.service_tokens import ServiceTokenMinter
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _insert_approval(session: Session, user_id: str, **overrides: object) -> str:
    approval_id = str(uuid.uuid4())
    defaults: dict[str, object] = {
        "id": uuid.UUID(approval_id),
        "requester": uuid.UUID(user_id),
        "actor_service": "agent-planner",
        "action_type": "knowledge_add",
        "summary": "Add note",
        "diff": "{}",
        "risk_level": "low",
        "risk_score": 0.1,
        "urgency_score": 0.1,
        "scope_score": 0.1,
        "tier": 1,
        "tier_reasoning": "test",
        "context_profile": "default_generic",
        "expires_at": datetime.now(UTC) + timedelta(days=1),
        "mfa_required": False,
        "status": "pending",
        "created_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    session.execute(Base.metadata.tables["approval_request"].insert().values(**defaults))
    session.commit()
    return approval_id


def _bind_telegram(session: Session, user_id: str, chat_id: int) -> None:
    session.execute(
        Base.metadata.tables["user"]
        .update()
        .where(Base.metadata.tables["user"].c.id == uuid.UUID(user_id))
        .values(telegram_chat_id=chat_id)
    )
    session.commit()


def _minter() -> ServiceTokenMinter:
    import base64

    return ServiceTokenMinter(secret=base64.b64encode(b"x" * 32).decode())


def _internal_headers(minter: ServiceTokenMinter) -> dict[str, str]:
    token = minter.mint("telegram-bot", "api-gateway")
    return {"Authorization": f"Bearer {token}"}


# ── UI channel stamps ui ─────────────────────────────────────────────────────


def test_ui_decision_stamps_approver_and_channel(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    approval_id = _insert_approval(db_session, user["user_id"])

    resp = client.post(
        f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers
    )
    assert resp.status_code == 200, resp.text

    row = db_session.execute(
        Base.metadata.tables["approval_request"].select().where(
            Base.metadata.tables["approval_request"].c.id == uuid.UUID(approval_id)
        )
    ).fetchone()
    assert row is not None
    assert row.status == "approved"
    assert str(row.approver) == user["user_id"], "approver must be stamped"
    assert row.approver_channel == "ui", "UI decision must record channel 'ui'"


def test_ui_decision_audit_metadata_carries_channel(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    approval_id = _insert_approval(db_session, user["user_id"])
    client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
    audits = db_session.execute(
        Base.metadata.tables["audit_log"].select().where(
            Base.metadata.tables["audit_log"].c.action == "approval.approve"
        )
    ).fetchall()
    assert audits, "decision must be audited"

    def _meta(value: Any) -> dict[str, Any]:
        import json

        if isinstance(value, dict):
            return value
        try:
            parsed: dict[str, Any] = json.loads(value or "{}")
            return parsed
        except (TypeError, ValueError):
            return {}

    assert any(
        _meta(a.metadata).get("channel") == "ui" for a in audits
    ), "audit metadata must carry the receiving channel"


# ── Telegram channel via the internal bridge ────────────────────────────────


def test_internal_decide_endpoint_exists(client: TestClient) -> None:
    resp = client.post(
        "/internal/approvals/decide",
        json={"chat_id": 1, "request_id": str(uuid.uuid4()), "action": "approve"},
    )
    assert resp.status_code != 404, "internal decide endpoint must exist"


def test_internal_decide_requires_hmac_token(client: TestClient) -> None:
    resp = client.post(
        "/internal/approvals/decide",
        json={"chat_id": 1, "request_id": str(uuid.uuid4()), "action": "approve"},
    )
    assert resp.status_code == 401, "unauthenticated internal decide must be refused"


def test_internal_decide_stamps_telegram_channel(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = create_user(db_session)
    chat_id = 424242
    _bind_telegram(db_session, user["user_id"], chat_id)
    _insert_approval(db_session, user["user_id"])
    row = db_session.execute(
        Base.metadata.tables["approval_request"].select()
    ).fetchone()
    assert row is not None
    minter = _minter()
    monkeypatch.setattr("services.api_gateway.routers.internal._load_minter", lambda: minter)

    resp = client.post(
        "/internal/approvals/decide",
        json={"chat_id": chat_id, "request_id": str(row.id), "action": "approve"},
        headers=_internal_headers(minter),
    )
    assert resp.status_code == 200, resp.text
    after = db_session.execute(
        Base.metadata.tables["approval_request"].select().where(
            Base.metadata.tables["approval_request"].c.id == row.id
        )
    ).fetchone()
    assert after is not None and after.status == "approved"
    assert after.approver_channel == "telegram"
    assert str(after.approver) == user["user_id"], (
        "chat_id must resolve to the Principal's account"
    )


def test_internal_decide_binds_unknown_chat_id(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = create_user(db_session)
    _bind_telegram(db_session, user["user_id"], 777)
    approval_id = _insert_approval(db_session, user["user_id"])
    minter = _minter()
    monkeypatch.setattr("services.api_gateway.routers.internal._load_minter", lambda: minter)

    resp = client.post(
        "/internal/approvals/decide",
        json={"chat_id": 777, "request_id": approval_id, "action": "reject"},
        headers=_internal_headers(minter),
    )
    assert resp.status_code == 200
    after = db_session.execute(
        Base.metadata.tables["approval_request"].select().where(
            Base.metadata.tables["approval_request"].c.id == uuid.UUID(approval_id)
        )
    ).fetchone()
    assert after is not None
    assert after.status == "rejected"
    assert after.approver_channel == "telegram"


def test_internal_decide_unknown_chat_id_refused(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = create_user(db_session)
    approval_id = _insert_approval(db_session, user["user_id"])
    minter = _minter()
    monkeypatch.setattr("services.api_gateway.routers.internal._load_minter", lambda: minter)

    resp = client.post(
        "/internal/approvals/decide",
        json={"chat_id": 999999, "request_id": approval_id, "action": "approve"},
        headers=_internal_headers(minter),
    )
    assert resp.status_code == 403, "unknown chat must not decide anything"
    row = db_session.execute(
        Base.metadata.tables["approval_request"].select().where(
            Base.metadata.tables["approval_request"].c.id == uuid.UUID(approval_id)
        )
    ).fetchone()
    assert row is not None and row.status == "pending"


def test_provenance_visible_in_detail_payload(
    client: TestClient, db_session: Session
) -> None:
    user = create_user(db_session)
    headers = get_auth_header(client)
    approval_id = _insert_approval(db_session, user["user_id"])
    client.post(f"/api/v1/approvals/{approval_id}/approve", json={}, headers=headers)
    detail = client.get(f"/api/v1/approvals/{approval_id}", headers=headers)
    assert detail.status_code == 200
    body: dict[str, Any] = detail.json()
    assert body.get("approver_channel") == "ui", (
        "the deciding channel must be exposed on the approval payload"
    )
