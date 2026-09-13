"""P2-T03: Argon2id password hashing — m=64MB, t=3, p=4."""

from __future__ import annotations

import pytest

from mike_common.security.passwords import (
    PasswordHasher,
    hash_password,
    needs_rehash,
    verify_password,
)


class TestArgon2id:
    def test_hash_and_verify_roundtrip(self) -> None:
        h = hash_password("correct horse battery staple 42")
        assert verify_password("correct horse battery staple 42", h) is True

    def test_wrong_password_fails(self) -> None:
        h = hash_password("correct horse battery staple 42")
        assert verify_password("wrong password entirely", h) is False

    def test_hash_is_argon2id(self) -> None:
        h = hash_password("whatever-long-enough-password")
        assert h.startswith("$argon2id$")

    def test_hash_is_salted_unique(self) -> None:
        a = hash_password("same input password 1")
        b = hash_password("same input password 1")
        assert a != b

    def test_parameters_m64_t3_p4(self) -> None:
        """Spec: Argon2 m=64MB t=3 p=4 (P2-T03 acceptance)."""
        h = hash_password("parameter check password 1")
        parts = h.split("$")
        # $argon2id$v=19$m=65536,t=3,p=4$...
        params = parts[3]
        assert "m=65536" in params, params  # 64 MB in KiB
        assert "t=3" in params
        assert "p=4" in params

    def test_short_password_rejected(self) -> None:
        with pytest.raises(ValueError, match="16"):
            hash_password("short")  # spec RegisterRequest: min_length=16

    def test_min_16_chars_accepted(self) -> None:
        h = hash_password("sixteen-chars-ok")
        assert verify_password("sixteen-chars-ok", h) is True

    def test_needs_rehash_when_weaker_params(self) -> None:
        weak = PasswordHasher(time_cost=2, memory_cost=8_192, parallelism=1)
        h = weak.hash("rehash candidate password")
        assert needs_rehash(h) is True

    def test_no_rehash_on_current_params(self) -> None:
        h = hash_password("current parameter password")
        assert needs_rehash(h) is False

    def test_empty_password_rejected(self) -> None:
        with pytest.raises(ValueError):
            hash_password("")
