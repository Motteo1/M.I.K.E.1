"""P2-T03: HMAC service tokens — ±30s window, tamper, replay across services."""

from __future__ import annotations

import pytest

from mike_common.security.service_tokens import ServiceTokenError, ServiceTokenMinter


@pytest.fixture()
def minter(hmac_secret: str) -> ServiceTokenMinter:
    return ServiceTokenMinter(secret=hmac_secret)


class TestServiceTokens:
    def test_mint_and_verify_roundtrip(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="api-gateway", audience="knowledge-bank")
        claims = minter.verify(
            token, expected_sender="api-gateway", expected_audience="knowledge-bank"
        )
        assert claims.sender == "api-gateway"
        assert claims.audience == "knowledge-bank"

    def test_token_is_compact_3_parts(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="a", audience="b")
        assert len(token.split(".")) == 3

    def test_window_is_30s_by_default(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="a", audience="b")
        payload = minter._decode_unverified(token)
        assert payload["exp"] - payload["iat"] == 30

    def test_expired_beyond_window_rejected(
        self, hmac_secret: str
    ) -> None:
        minter = ServiceTokenMinter(secret=hmac_secret, window_seconds=-60)
        token = minter.mint(sender="a", audience="b")
        with pytest.raises(ServiceTokenError):
            minter.verify(token, expected_sender="a", expected_audience="b")

    def test_wrong_audience_rejected(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="api-gateway", audience="knowledge-bank")
        with pytest.raises(ServiceTokenError):
            minter.verify(
                token, expected_sender="api-gateway", expected_audience="search-net"
            )

    def test_wrong_sender_rejected(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="builder-agent", audience="docker-proxy")
        with pytest.raises(ServiceTokenError):
            minter.verify(
                token, expected_sender="api-gateway", expected_audience="docker-proxy"
            )

    def test_tampered_signature_rejected(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="a", audience="b")
        h, p, s = token.split(".")
        bad_sig = ("A" if s[0] != "A" else "B") + s[1:]
        with pytest.raises(ServiceTokenError):
            minter.verify(f"{h}.{p}.{bad_sig}", expected_sender="a", expected_audience="b")

    def test_tampered_payload_rejected(self, minter: ServiceTokenMinter) -> None:
        token = minter.mint(sender="a", audience="b")
        h, p, s = token.split(".")
        forged = p[:-2] + ("AA" if p[-2:] != "AA" else "BB")
        with pytest.raises(ServiceTokenError):
            minter.verify(f"{h}.{forged}.{s}", expected_sender="a", expected_audience="b")

    def test_secret_must_be_32_bytes(self) -> None:
        with pytest.raises(ValueError, match="32"):
            ServiceTokenMinter(secret="too-short")

    def test_cross_service_key_mismatch_rejected(
        self, hmac_secret: str
    ) -> None:
        import base64

        other = ServiceTokenMinter(secret=base64.b64encode(b"y" * 32).decode())
        token = ServiceTokenMinter(secret=hmac_secret).mint(sender="a", audience="b")
        with pytest.raises(ServiceTokenError):
            other.verify(token, expected_sender="a", expected_audience="b")

    def test_time_drift_within_30s_accepted(self, hmac_secret: str) -> None:
        """Receiver clock up to ±30s off still verifies (window ±30s)."""
        future = ServiceTokenMinter(secret=hmac_secret, window_seconds=30, skew_seconds=45)
        past = ServiceTokenMinter(secret=hmac_secret, window_seconds=30, skew_seconds=-45)
        token = future.mint(sender="a", audience="b")
        assert past.verify(token, expected_sender="a", expected_audience="b") is not None
