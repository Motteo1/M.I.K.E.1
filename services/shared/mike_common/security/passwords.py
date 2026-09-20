"""Argon2id password hashing — m=64MB, t=3, p=4 (P2-T03 / ARCHITECTURE.md §5)."""

from __future__ import annotations

import hashlib
import hmac

from argon2 import PasswordHasher as _Argon2Hasher
from argon2.exceptions import VerifyMismatchError

# Spec defaults (env.example ARGON2_* values)
DEFAULT_MEMORY_COST = 65536  # 64 MB in KiB
DEFAULT_TIME_COST = 3
DEFAULT_PARALLELISM = 4
MIN_PASSWORD_LENGTH = 16  # RegisterRequest schema min_length


class PasswordHasher:
    """Thin wrapper around argon2.PasswordHasher with configurable parameters."""

    def __init__(
        self,
        time_cost: int = DEFAULT_TIME_COST,
        memory_cost: int = DEFAULT_MEMORY_COST,
        parallelism: int = DEFAULT_PARALLELISM,
        min_length: int = MIN_PASSWORD_LENGTH,
    ) -> None:
        self._hasher = _Argon2Hasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
        )
        self._time_cost = time_cost
        self._memory_cost = memory_cost
        self._parallelism = parallelism
        self._min_length = min_length

    def hash(self, password: str) -> str:
        """Hash *password* and return the encoded digest string."""
        if not password:
            raise ValueError("Password must not be empty.")
        if len(password) < self._min_length:
            raise ValueError(
                f"Password must be at least {self._min_length} characters long."
            )
        return self._hasher.hash(password)

    def verify(self, password: str, hash_str: str) -> bool:
        """Return True if *password* matches *hash_str*."""
        try:
            return self._hasher.verify(hash_str, password)
        except VerifyMismatchError:
            return False

    def check_needs_rehash(self, hash_str: str) -> bool:
        """Return True if the hash was produced with weaker parameters."""
        return self._hasher.check_needs_rehash(hash_str)


# ── Module-level convenience functions ────────────────────────────────────────

_default = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a password with default Argon2id parameters."""
    return _default.hash(password)


def verify_password(password: str, hash_str: str) -> bool:
    """Verify a password against an Argon2id hash."""
    return _default.verify(password, hash_str)


def needs_rehash(hash_str: str) -> bool:
    """Check whether a hash needs rehashing with stronger parameters."""
    return _default.check_needs_rehash(hash_str)


# ── PIN hashing (§4.2 Tier 2 second factor) ──────────────────────────────────
#
# UI/Telegram PINs are short (4-8 digits) by design, so Argon2id's memory
# hardness adds nothing over salted SHA-256 for this threat model (an offline
# attacker with the hash brute-forces any 4-digit PIN in milliseconds either
# way).  Same salted-SHA-256 scheme as the Telegram channel's hash_token.

_PIN_SALT = "mike-pin-v1"


def hash_pin(pin: str) -> str:
    """Hash a short UI/Telegram PIN for at-rest storage (§4.2)."""
    return hashlib.sha256(f"{_PIN_SALT}:{pin}".encode()).hexdigest()


def verify_pin(pin: str, pin_hash: str) -> bool:
    """Constant-time comparison of a PIN against its stored hash."""
    return hmac.compare_digest(hash_pin(pin), pin_hash)
