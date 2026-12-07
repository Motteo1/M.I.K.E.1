"""HMAC-signed inter-service tokens — ±30 s window (P2-T03 / P1-T06)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Any


class ServiceTokenError(Exception):
    """Raised when a service token is invalid, expired, or tampered."""


@dataclass(frozen=True)
class ServiceTokenClaims:
    """Verified claims from an inter-service token."""

    sender: str
    audience: str
    iat: float
    exp: float


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    pad = 4 - len(s) % 4
    return base64.urlsafe_b64decode(s + "=" * pad)


class ServiceTokenMinter:
    """Create and verify HMAC-signed JSON service tokens.

    Token format: ``header.payload.signature`` (compact JWT-like, but HMAC-only).
    The signature covers ``sender|audience|iat|exp`` via HMAC-SHA256.
    """

    def __init__(
        self,
        secret: str,
        window_seconds: int = 30,
        skew_seconds: int = 0,
    ) -> None:
        raw_key = base64.b64decode(secret)
        if len(raw_key) < 32:
            raise ValueError(
                f"HMAC secret must decode to at least 32 bytes, got {len(raw_key)}."
            )
        self._key = raw_key
        self._window = window_seconds
        self._skew = skew_seconds

    def mint(self, sender: str, audience: str) -> str:
        """Create a short-lived service token."""
        now = time.time()
        payload: dict[str, Any] = {
            "sender": sender,
            "audience": audience,
            "iat": now,
            "exp": now + self._window,
        }
        return self._sign(payload)

    def verify(
        self,
        token: str,
        expected_sender: str,
        expected_audience: str,
    ) -> ServiceTokenClaims:
        """Verify a service token and return claims.

        Checks signature, window, sender, and audience — in that order: no
        claim may influence a decision before the signature is verified.
        """
        self._verify_signature(token)
        payload = self._decode_unverified(token)

        # Window check (skew widens acceptance in both directions for clock drift)
        now = time.time()
        iat = float(payload.get("iat", 0))
        exp = float(payload.get("exp", 0))
        skew = abs(self._skew)
        if now < iat - skew or now > exp + skew:
            raise ServiceTokenError("Token expired or not yet valid")

        if payload.get("sender") != expected_sender:
            raise ServiceTokenError(
                f"Sender mismatch: expected {expected_sender!r}, got {payload.get('sender')!r}"
            )
        if payload.get("audience") != expected_audience:
            raise ServiceTokenError(
                f"Audience mismatch: expected {expected_audience!r}, got {payload.get('audience')!r}"
            )

        return ServiceTokenClaims(
            sender=payload["sender"],
            audience=payload["audience"],
            iat=iat,
            exp=exp,
        )

    # ── Internal helpers ──────────────────────────────────────────────────

    def _sign(self, payload: dict[str, Any]) -> str:
        header = _b64url_encode(json.dumps({"alg": "HS256"}).encode())
        body = _b64url_encode(json.dumps(payload).encode())
        signing_input = f"{header}.{body}"
        sig = hmac.new(
            self._key, signing_input.encode("utf-8"), hashlib.sha256
        ).digest()
        return f"{signing_input}.{_b64url_encode(sig)}"

    def _verify_signature(self, token: str) -> None:
        parts = token.split(".")
        if len(parts) != 3:
            raise ServiceTokenError("Malformed token: expected 3 parts")
        signing_input = f"{parts[0]}.{parts[1]}"
        expected_sig = hmac.new(
            self._key, signing_input.encode("utf-8"), hashlib.sha256
        ).digest()
        try:
            actual_sig = _b64url_decode(parts[2])
        except (TypeError, ValueError) as exc:  # binascii.Error is a ValueError
            raise ServiceTokenError("Malformed signature encoding") from exc
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ServiceTokenError("Signature mismatch")

    def _decode_unverified(self, token: str) -> dict[str, Any]:
        """Decode payload without verifying signature (for pre-check)."""
        parts = token.split(".")
        if len(parts) != 3:
            raise ServiceTokenError("Malformed token: expected 3 parts")
        try:
            result: dict[str, Any] = json.loads(_b64url_decode(parts[1]))
            return result
        except (json.JSONDecodeError, ValueError) as exc:
            raise ServiceTokenError("Invalid payload encoding") from exc
