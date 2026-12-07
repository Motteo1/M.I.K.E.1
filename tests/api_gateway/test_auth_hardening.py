"""Auth hardening: closed registration and role-preserving refresh.

Registration is closed by default (``MIKE_ALLOW_REGISTRATION=false``): the first
account on an empty database bootstraps the owner as ``admin``; afterwards only
an authenticated admin may create accounts. Refresh tokens carry no role, so
the role is re-read from the database on every rotation.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import jwt

from mike_common.db import Base
from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session


def _claims(token: str) -> dict[str, Any]:
    decoded: dict[str, Any] = jwt.decode(token, options={"verify_signature": False})
    return decoded


def _user_row(session: Session, username: str) -> Any:
    table = Base.metadata.tables["user"]
    return session.execute(table.select().where(table.c.username == username)).fetchone()


def _promote_to_admin(session: Session, user_id: str) -> None:
    table = Base.metadata.tables["user"]
    session.execute(
        table.update().where(table.c.id == uuid.UUID(user_id)).values(role="admin")
    )
    session.commit()


class TestRegistrationGate:
    def test_first_account_bootstraps_admin(
        self, client: TestClient, db_session: Session
    ) -> None:
        resp = client.post(
            "/auth/register", json={"username": "owner", "password": "x" * 16}
        )
        assert resp.status_code == 200, resp.text
        assert _claims(resp.json()["access_token"])["role"] == "admin"
        row = _user_row(db_session, "owner")
        assert row is not None and row.role == "admin"

    def test_registration_closed_after_first_user(
        self, client: TestClient, db_session: Session
    ) -> None:
        create_user(db_session)
        resp = client.post(
            "/auth/register", json={"username": "intruder", "password": "x" * 16}
        )
        assert resp.status_code == 403
        assert _user_row(db_session, "intruder") is None

        audit = Base.metadata.tables["audit_log"]
        rows = db_session.execute(
            audit.select().where(audit.c.action == "auth.register")
        ).fetchall()
        assert rows and any(r.result == "denied" for r in rows), (
            "a refused registration must be audit-logged (§4.7)"
        )

    def test_registration_reopens_with_env_flag(
        self, client: TestClient, db_session: Session, monkeypatch: Any
    ) -> None:
        monkeypatch.setenv("MIKE_ALLOW_REGISTRATION", "true")
        create_user(db_session)
        resp = client.post(
            "/auth/register", json={"username": "second", "password": "x" * 16}
        )
        assert resp.status_code == 200, resp.text
        assert _claims(resp.json()["access_token"])["role"] == "user"

    def test_self_registration_cannot_claim_admin(
        self, client: TestClient, db_session: Session, monkeypatch: Any
    ) -> None:
        monkeypatch.setenv("MIKE_ALLOW_REGISTRATION", "1")
        create_user(db_session)
        resp = client.post(
            "/auth/register",
            json={"username": "sneaky", "password": "x" * 16, "role": "admin"},
        )
        assert resp.status_code == 200, resp.text
        row = _user_row(db_session, "sneaky")
        assert row is not None and row.role == "user"

    def test_admin_can_create_user(
        self, client: TestClient, db_session: Session
    ) -> None:
        admin = create_user(db_session, username="boss")
        _promote_to_admin(db_session, admin["user_id"])
        headers = get_auth_header(client, username="boss")
        resp = client.post(
            "/auth/register",
            json={"username": "staff", "password": "x" * 16, "role": "admin"},
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        row = _user_row(db_session, "staff")
        assert row is not None and row.role == "admin"

    def test_plain_user_cannot_create_user(
        self, client: TestClient, db_session: Session
    ) -> None:
        create_user(db_session)
        headers = get_auth_header(client)
        resp = client.post(
            "/auth/register",
            json={"username": "staff", "password": "x" * 16},
            headers=headers,
        )
        assert resp.status_code == 403


class TestRefreshHardening:
    def test_refresh_preserves_admin_role(
        self, client: TestClient, db_session: Session
    ) -> None:
        admin = create_user(db_session, username="boss")
        _promote_to_admin(db_session, admin["user_id"])
        login = client.post(
            "/auth/login", json={"username": "boss", "password": "x" * 16}
        )
        assert login.status_code == 200
        refreshed = client.post(
            "/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
        )
        assert refreshed.status_code == 200, refreshed.text
        assert _claims(refreshed.json()["access_token"])["role"] == "admin", (
            "refresh must not downgrade an admin to 'user'"
        )

    def test_refresh_reports_access_ttl(
        self, client: TestClient, db_session: Session
    ) -> None:
        create_user(db_session)
        login = client.post(
            "/auth/login", json={"username": "testuser", "password": "x" * 16}
        )
        refreshed = client.post(
            "/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
        )
        assert refreshed.status_code == 200
        assert refreshed.json()["expires_in"] == 900, (
            "expires_in describes the access token, not the 7-day refresh TTL"
        )

    def test_refresh_of_deleted_account_rejected(
        self, client: TestClient, db_session: Session
    ) -> None:
        user = create_user(db_session)
        login = client.post(
            "/auth/login", json={"username": "testuser", "password": "x" * 16}
        )
        table = Base.metadata.tables["user"]
        db_session.execute(table.delete().where(table.c.id == uuid.UUID(user["user_id"])))
        db_session.commit()
        refreshed = client.post(
            "/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
        )
        assert refreshed.status_code == 401
