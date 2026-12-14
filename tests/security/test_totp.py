"""P2-T03: TOTP — provisioning, ±1 window verification, 10 scratch codes."""

from __future__ import annotations

import time

import pytest

from mike_common.security.totp import (
    TotpManager,
    generate_provisioning_uri,
    verify_totp,
)


@pytest.fixture()
def manager() -> TotpManager:
    return TotpManager(account_name="mike@local", issuer="Project Mike")


class TestTotp:
    def test_secret_is_base32(self, manager: TotpManager) -> None:
        secret = manager.generate_secret()
        assert len(secret) >= 32
        assert all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567" for c in secret)

    def test_provisioning_uri_contains_issuer(self, manager: TotpManager) -> None:
        uri = generate_provisioning_uri("ABCDEF234567CDEF", "alice")
        assert "otpauth://totp/Project%20Mike:alice" in uri
        assert "issuer=Project+Mike" in uri or "issuer=Project%20Mike" in uri

    def test_current_code_verifies(self, manager: TotpManager) -> None:
        secret = manager.generate_secret()
        code = manager.now_code(secret)
        assert manager.verify(secret, code) is True

    def test_adjacent_window_verifies(self, manager: TotpManager) -> None:
        """Spec: ±1 time-step window accepted (P2-T03 acceptance)."""
        secret = manager.generate_secret()
        step = 30
        now = int(time.time())
        prev_code = manager.code_at(secret, now - step)
        next_code = manager.code_at(secret, now + step)
        assert manager.verify(secret, prev_code) is True
        assert manager.verify(secret, next_code) is True

    def test_two_windows_away_rejected(self, manager: TotpManager) -> None:
        secret = manager.generate_secret()
        now = int(time.time())
        far_code = manager.code_at(secret, now - 2 * 30)
        assert manager.verify(secret, far_code) is False

    def test_garbage_code_rejected(self, manager: TotpManager) -> None:
        secret = manager.generate_secret()
        # A six-digit string must be rejected unless it happens to BE the
        # valid code for one of the accepted windows (±1 step; ~1e-6 per run,
        # and in that case rejecting it would be wrong anyway). The old
        # `... is False or True` made the whole assertion vacuous
        # (review 2026-12-13 §7).
        now = int(time.time())
        window_codes = {manager.code_at(secret, now + step) for step in (-30, 0, 30)}
        if "000000" not in window_codes:
            assert manager.verify(secret, "000000") is False
        assert manager.verify(secret, "not-a-code") is False
        assert manager.verify(secret, "") is False

    def test_scratch_codes_generated_and_valid(self, manager: TotpManager) -> None:
        """Spec: 10 one-time scratch codes."""
        scratch = manager.generate_scratch_codes()
        assert len(scratch) == 10
        hashed = manager.hash_scratch_codes(scratch)
        for code in scratch:
            assert manager.verify_scratch(code, hashed) is True

    def test_scratch_code_single_use_semantics(self, manager: TotpManager) -> None:
        scratch = manager.generate_scratch_codes()
        hashed = manager.hash_scratch_codes(scratch)
        code = scratch[0]
        assert manager.consume_scratch(code, hashed) is True
        assert manager.consume_scratch(code, hashed) is False  # consumed

    def test_verify_helper_function(self, manager: TotpManager) -> None:
        secret = manager.generate_secret()
        code = manager.now_code(secret)
        assert verify_totp(secret, code) is True

    def test_wrong_secret_never_verifies(self, manager: TotpManager) -> None:
        s1 = manager.generate_secret()
        s2 = manager.generate_secret()
        code = manager.now_code(s2)
        assert manager.verify(s1, code) is False
