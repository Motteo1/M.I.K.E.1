"""P2-T03: JWT RS256 — 15-min access tokens, 7-day refresh, claims, tamper."""

from __future__ import annotations

import jwt
import pytest

from mike_common.security.jwt_manager import (
    AccessTokenClaims,
    JWTManager,
    TokenPair,
)


@pytest.fixture()
def mgr(rsa_private_pem: bytes, rsa_public_pem: bytes) -> JWTManager:
    return JWTManager(
        private_key_pem=rsa_private_pem,
        public_key_pem=rsa_public_pem,
        access_ttl_seconds=900,
        refresh_ttl_seconds=7 * 24 * 3600,
        issuer="mike-api-gateway",
    )


CLAIMS = {
    "sub": "0f9c1e2a-1111-4222-8333-444455556666",
    "role": "user",
    "token_id": "abc123",
}


class TestAccessTokens:
    def test_roundtrip_decodes_claims(self, mgr: JWTManager) -> None:
        token = mgr.issue_access(**CLAIMS)
        decoded = mgr.verify_access(token)
        assert decoded.sub == CLAIMS["sub"]
        assert decoded.role == "user"
        assert decoded.token_id == "abc123"

    def test_alg_is_rs256(self, mgr: JWTManager) -> None:
        token = mgr.issue_access(**CLAIMS)
        header = jwt.get_unverified_header(token)
        assert header["alg"] == "RS256"

    def test_expiry_is_15_minutes(self, mgr: JWTManager) -> None:
        token = mgr.issue_access(**CLAIMS)
        payload = jwt.decode(token, options={"verify_signature": False})
        assert payload["exp"] - payload["iat"] == 900

    def test_expired_token_rejected(self, rsa_private_pem: bytes, rsa_public_pem: bytes) -> None:
        mgr = JWTManager(
            private_key_pem=rsa_private_pem,
            public_key_pem=rsa_public_pem,
            access_ttl_seconds=-10,
            refresh_ttl_seconds=60,
            issuer="mike-api-gateway",
        )
        token = mgr.issue_access(**CLAIMS)
        with pytest.raises(jwt.ExpiredSignatureError):
            mgr.verify_access(token)

    def test_tampered_payload_rejected(self, mgr: JWTManager) -> None:
        token = mgr.issue_access(**CLAIMS)
        header, payload, sig = token.split(".")
        forged_payload = payload[:-2] + ("AA" if payload[-2:] != "AA" else "BB")
        with pytest.raises(jwt.InvalidTokenError):
            mgr.verify_access(f"{header}.{forged_payload}.{sig}")

    def test_wrong_key_rejected(self, mgr: JWTManager, rsa_private_pem: bytes) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa as _rsa

        other = _rsa.generate_private_key(public_exponent=65537, key_size=2048)
        other_pub = other.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        token = mgr.issue_access(**CLAIMS)
        rogue = JWTManager(
            private_key_pem=rsa_private_pem,
            public_key_pem=other_pub,
            access_ttl_seconds=900,
            refresh_ttl_seconds=60,
            issuer="mike-api-gateway",
        )
        with pytest.raises(jwt.InvalidSignatureError):
            rogue.verify_access(token)

    def test_alg_confusion_hs256_rejected(self, mgr: JWTManager) -> None:
        token = mgr.issue_access(**CLAIMS)
        with pytest.raises(jwt.InvalidTokenError):
            jwt.decode(
                token,
                key="attacker-controlled-secret",
                algorithms=["HS256"],
                audience=None,
                issuer="mike-api-gateway",
            )


class TestRefreshTokens:
    def test_refresh_roundtrip_and_binding(self, mgr: JWTManager) -> None:
        pair: TokenPair = mgr.issue_refresh(
            user_id="0f9c1e2a-1111-4222-8333-444455556666",
            ip_address="192.168.1.10",
            user_agent="pytest-agent",
        )
        assert pair.expires_in == 7 * 24 * 3600
        claims = mgr.verify_refresh(
            pair.token, ip_address="192.168.1.10", user_agent="pytest-agent"
        )
        assert claims.ip_address == "192.168.1.10"

    def test_refresh_ip_binding_enforced(self, mgr: JWTManager) -> None:
        pair = mgr.issue_refresh(
            user_id="u", ip_address="192.168.1.10", user_agent="ua"
        )
        with pytest.raises(jwt.InvalidTokenError):
            mgr.verify_refresh(
                pair.token, ip_address="10.9.8.7", user_agent="ua"
            )

    def test_refresh_ua_binding_enforced(self, mgr: JWTManager) -> None:
        pair = mgr.issue_refresh(
            user_id="u", ip_address="192.168.1.10", user_agent="ua"
        )
        with pytest.raises(jwt.InvalidTokenError):
            mgr.verify_refresh(
                pair.token, ip_address="192.168.1.10", user_agent="other-ua"
            )

    def test_refresh_expiry_is_7_days(self, mgr: JWTManager) -> None:
        pair = mgr.issue_refresh(user_id="u", ip_address="ip", user_agent="ua")
        payload = jwt.decode(pair.token, options={"verify_signature": False})
        assert payload["exp"] - payload["iat"] == 7 * 24 * 3600


class TestClaimsModel:
    def test_claims_pydantic_model(self) -> None:
        c = AccessTokenClaims(
            sub="u", role="admin", token_id="t", iat=0, exp=900
        )
        assert c.role == "admin"
