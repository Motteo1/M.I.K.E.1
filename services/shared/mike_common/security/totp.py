"""TOTP — provisioning, ±1 time-step verification, 10 scratch codes (P2-T03)."""

from __future__ import annotations

import hashlib
import secrets
import string
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

import pyotp

# Default configuration (matches env.example)
DEFAULT_ISSUER = "Project Mike"
DEFAULT_WINDOW = 1  # ±1 time-step (30 s each)
SCRATCH_COUNT = 10
SCRATCH_LENGTH = 10
SCRATCH_CHARSET = string.ascii_uppercase + string.digits  # A-Z0-9


class TotpManager:
    """Manage TOTP secrets, provisioning, and scratch codes."""

    def __init__(
        self,
        account_name: str = "mike@local",
        issuer: str = DEFAULT_ISSUER,
        window: int = DEFAULT_WINDOW,
    ) -> None:
        self._account_name = account_name
        self._issuer = issuer
        self._window = window

    def generate_secret(self) -> str:
        """Generate a cryptographically random Base32 TOTP secret."""
        return pyotp.random_base32(length=32)

    def now_code(self, secret: str) -> str:
        """Return the current 6-digit TOTP code."""
        totp = pyotp.TOTP(secret)
        return totp.now()

    def code_at(self, secret: str, timestamp: int) -> str:
        """Return the 6-digit TOTP code valid at *timestamp* (Unix seconds)."""
        totp = pyotp.TOTP(secret)
        return totp.at(timestamp)

    def verify(self, secret: str, code: str) -> bool:
        """Verify *code* against the current time-step ± window."""
        if not code or not code.isdigit():
            return False
        totp = pyotp.TOTP(secret)
        return totp.verify(code, valid_window=self._window)

    def generate_scratch_codes(self) -> list[str]:
        """Generate 10 one-time scratch codes (10-char alphanumeric)."""
        return [
            "".join(secrets.choice(SCRATCH_CHARSET) for _ in range(SCRATCH_LENGTH))
            for _ in range(SCRATCH_COUNT)
        ]

    def hash_scratch_codes(self, codes: Sequence[str]) -> list[str]:
        """Return salted SHA-256 hashes of scratch codes."""
        return [self._hash_scratch(c) for c in codes]

    def verify_scratch(self, code: str, hashed_codes: list[str]) -> bool:
        """Check if *code* matches any of the hashed scratch codes."""
        h = self._hash_scratch(code)
        return any(h == stored for stored in hashed_codes)

    def consume_scratch(self, code: str, hashed_codes: list[str]) -> bool:
        """Consume (remove) a scratch code if valid. Returns True on success."""
        h = self._hash_scratch(code)
        for i, stored in enumerate(hashed_codes):
            if h == stored:
                hashed_codes.pop(i)
                return True
        return False

    def _hash_scratch(self, code: str) -> str:
        """Salted SHA-256 hash for scratch code storage."""
        salted = f"mike-scratch:{code}"
        return hashlib.sha256(salted.encode()).hexdigest()


# ── Module-level convenience functions ────────────────────────────────────────


def generate_provisioning_uri(secret: str, account_name: str) -> str:
    """Generate an otpauth:// URI for QR code generation."""
    totp = pyotp.TOTP(secret)
    return totp.provisioning_uri(name=account_name, issuer_name=DEFAULT_ISSUER)


def verify_totp(secret: str, code: str) -> bool:
    """Convenience function: verify a TOTP code with default settings."""
    manager = TotpManager()
    return manager.verify(secret, code)
