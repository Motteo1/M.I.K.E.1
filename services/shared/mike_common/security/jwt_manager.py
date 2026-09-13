"""JWT RS256 manager — 15-min access, 7-day refresh with IP/UA binding (P2-T03)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

import jwt
from pydantic import BaseModel


class AccessTokenClaims(BaseModel):
    """Pydantic model for decoded access-token claims."""

    sub: str
    role: str
    token_id: str
    iat: float
    exp: float


class RefreshTokenClaims(BaseModel):
    """Pydantic model for decoded refresh-token claims."""

    sub: str
    token_id: str
    ip_address: str
    user_agent: str
    iat: float
    exp: float


@dataclass(frozen=True)
class TokenPair:
    """Issued access + refresh token pair."""

    access: str
    token: str
    expires_in: int  # refresh TTL seconds


class JWTManager:
    """RS256 JWT issuer and verifier.

    Parameters match ARCHITECTURE.md §5 and env.example:
      - Access tokens: 900 s (15 min), RS256
      - Refresh tokens: 7 days, IP + User-Agent bound, RS256
    """

    def __init__(
        self,
        private_key_pem: bytes,
        public_key_pem: bytes,
        access_ttl_seconds: int = 900,
        refresh_ttl_seconds: int = 7 * 24 * 3600,
        issuer: str = "mike-api-gateway",
    ) -> None:
        self._private = private_key_pem
        self._public = public_key_pem
        self._access_ttl = access_ttl_seconds
        self._refresh_ttl = refresh_ttl_seconds
        self._issuer = issuer

    # ── Access tokens ─────────────────────────────────────────────────────

    def issue_access(self, sub: str, role: str, token_id: str | None = None) -> str:
        """Issue a short-lived RS256 access token."""
        now = time.time()
        payload: dict[str, object] = {
            "sub": sub,
            "role": role,
            "token_id": token_id or uuid.uuid4().hex,
            "iat": now,
            "exp": now + self._access_ttl,
            "iss": self._issuer,
            "type": "access",
        }
        return jwt.encode(payload, self._private, algorithm="RS256")

    def verify_access(self, token: str) -> AccessTokenClaims:
        """Decode and verify an access token.  Raises on any failure."""
        decoded: dict[str, object] = jwt.decode(
            token,
            self._public,
            algorithms=["RS256"],
            issuer=self._issuer,
        )
        if decoded.get("type") != "access":
            raise jwt.InvalidTokenError("Not an access token")
        return AccessTokenClaims(**decoded)

    # ── Refresh tokens ────────────────────────────────────────────────────

    def issue_refresh(
        self,
        user_id: str,
        ip_address: str,
        user_agent: str,
    ) -> TokenPair:
        """Issue a long-lived refresh token bound to IP + User-Agent."""
        now = time.time()
        payload: dict[str, object] = {
            "sub": user_id,
            "token_id": uuid.uuid4().hex,
            "ip_address": ip_address,
            "user_agent": user_agent,
            "iat": now,
            "exp": now + self._refresh_ttl,
            "iss": self._issuer,
            "type": "refresh",
        }
        token = jwt.encode(payload, self._private, algorithm="RS256")
        return TokenPair(access="", token=token, expires_in=self._refresh_ttl)

    def verify_refresh(
        self,
        token: str,
        ip_address: str,
        user_agent: str,
    ) -> RefreshTokenClaims:
        """Decode and verify a refresh token, enforcing IP + UA binding."""
        decoded: dict[str, object] = jwt.decode(
            token,
            self._public,
            algorithms=["RS256"],
            issuer=self._issuer,
        )
        if decoded.get("type") != "refresh":
            raise jwt.InvalidTokenError("Not a refresh token")
        if decoded.get("ip_address") != ip_address:
            raise jwt.InvalidTokenError("IP address mismatch")
        if decoded.get("user_agent") != user_agent:
            raise jwt.InvalidTokenError("User-Agent mismatch")
        return RefreshTokenClaims(**decoded)
