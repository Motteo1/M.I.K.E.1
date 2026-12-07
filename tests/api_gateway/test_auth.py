"""P2-T05: API Gateway — Auth endpoints (register, login, refresh, TOTP)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.api_gateway.conftest import create_user, get_auth_header

if TYPE_CHECKING:
    import pytest
    from fastapi.testclient import TestClient


class TestRegister:
    def test_register_creates_user(self, client: TestClient, db_session: object) -> None:
        resp = client.post("/auth/register", json={"username": "newuser", "password": "x" * 16})
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

    def test_register_short_password_rejected(self, client: TestClient) -> None:
        resp = client.post("/auth/register", json={"username": "user", "password": "short"})
        assert resp.status_code == 422

    def test_register_duplicate_username_rejected(
        self, client: TestClient, db_session: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Closed registration answers 403 before the duplicate check, so this
        # test opens sign-up to exercise the 409 path itself.
        monkeypatch.setenv("MIKE_ALLOW_REGISTRATION", "true")
        create_user(db_session)  # type: ignore[arg-type]
        resp = client.post("/auth/register", json={"username": "testuser", "password": "x" * 16})
        assert resp.status_code in (400, 409)


class TestLogin:
    def test_login_success(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        resp = client.post("/auth/login", json={"username": "testuser", "password": "x" * 16})
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["expires_in"] == 900

    def test_login_wrong_password(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        resp = client.post("/auth/login", json={"username": "testuser", "password": "wrongpassword"})
        assert resp.status_code == 401

    def test_login_nonexistent_user(self, client: TestClient) -> None:
        resp = client.post("/auth/login", json={"username": "nobody", "password": "x" * 16})
        assert resp.status_code == 401


class TestRefresh:
    def test_refresh_returns_new_tokens(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        login_resp = client.post("/auth/login", json={"username": "testuser", "password": "x" * 16})
        refresh_token = login_resp.json()["refresh_token"]
        resp = client.post("/auth/refresh", json={"refresh_token": refresh_token})
        assert resp.status_code == 200
        assert "access_token" in resp.json()

    def test_refresh_invalid_token_rejected(self, client: TestClient) -> None:
        resp = client.post("/auth/refresh", json={"refresh_token": "garbage"})
        assert resp.status_code == 401


class TestTotpSetup:
    def test_totp_setup_returns_secret_and_uri(self, client: TestClient) -> None:
        resp = client.post("/auth/totp/setup")
        assert resp.status_code == 200
        data = resp.json()
        assert "secret" in data
        assert "provisioning_uri" in data
        assert len(data["secret"]) >= 32


class TestProtectedRoutes:
    def test_access_without_token(self, client: TestClient) -> None:
        resp = client.get("/api/v1/approvals")
        assert resp.status_code == 401

    def test_access_with_valid_token(self, client: TestClient, db_session: object) -> None:
        create_user(db_session)  # type: ignore[arg-type]
        headers = get_auth_header(client)
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 200

    def test_access_with_invalid_token(self, client: TestClient) -> None:
        headers = {"Authorization": "Bearer invalid.token.here"}
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 401

    def test_access_with_expired_token(self, client: TestClient, db_session: object, rsa_private_pem: bytes, rsa_public_pem: bytes) -> None:
        from mike_common.security.jwt_manager import JWTManager

        # Create a manager with negative TTL to produce expired tokens
        expired_mgr = JWTManager(
            private_key_pem=rsa_private_pem,
            public_key_pem=rsa_public_pem,
            access_ttl_seconds=-10,
            refresh_ttl_seconds=60,
            issuer="mike-api-gateway",
        )
        create_user(db_session)  # type: ignore[arg-type]
        # Get a valid token first, then try with expired
        token = expired_mgr.issue_access(sub="fake", role="user")
        headers = {"Authorization": f"Bearer {token}"}
        resp = client.get("/api/v1/approvals", headers=headers)
        assert resp.status_code == 401
