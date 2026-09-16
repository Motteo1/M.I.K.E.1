"""PIN / password tier security (§4.2 authentication matrix).

Tier 2 approvals re-enter the Telegram PIN; Tier 3 additionally requires
the account password via an ephemeral challenge.  Secrets are stored as
salted SHA-256 hashes — never plaintext.
"""

from __future__ import annotations

import hashlib
import hmac


def hash_token(token: str, salt: str | None = None) -> str:
    """Deterministically hash a token (salt fixed per-token in DB use)."""
    salt = salt or "mike-telegram-v1"
    return hashlib.sha256(f"{salt}:{token}".encode()).hexdigest()


class TelegramPinManager:
    """In-memory PIN/password store hashed at rest (DB-backed in Phase 4)."""

    def __init__(self) -> None:
        self._pin_hashes: dict[int, str] = {}
        self._password_hashes: dict[int, str] = {}

    def set_pin(self, *, chat_id: int, pin: str) -> None:
        self._pin_hashes[chat_id] = hash_token(pin)

    def clear_pin(self, chat_id: int) -> None:
        self._pin_hashes.pop(chat_id, None)

    def set_password(self, *, chat_id: int, password: str) -> None:
        self._password_hashes[chat_id] = hash_token(password)

    def verify_pin(self, chat_id: int, pin: str | None) -> bool:
        expected = self._pin_hashes.get(chat_id)
        if expected is None or pin is None:
            return False
        return hmac.compare_digest(expected, hash_token(pin))

    def verify_password(self, chat_id: int, password: str | None) -> bool:
        expected = self._password_hashes.get(chat_id)
        if expected is None or password is None:
            return False
        return hmac.compare_digest(expected, hash_token(password))

    def authorize(
        self,
        *,
        tier: int,
        chat_id: int,
        pin: str | None = None,
        password: str | None = None,
    ) -> bool:
        """Check the §4.2 matrix for the given tier."""
        if tier <= 1:
            return True
        if not self.verify_pin(chat_id, pin):
            return False
        return not (tier >= 3 and not self.verify_password(chat_id, password))


__all__ = ["TelegramPinManager", "hash_token"]
