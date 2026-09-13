"""Shared fixtures: RSA keypair (JWT RS256) and HMAC secret."""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


@pytest.fixture(scope="session")
def rsa_private_pem() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


@pytest.fixture(scope="session")
def rsa_public_pem(rsa_private_pem: bytes) -> bytes:
    key = serialization.load_pem_private_key(rsa_private_pem, password=None)
    pub = key.public_key()  # type: ignore[attr-defined]
    return pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


@pytest.fixture()
def hmac_secret() -> str:
    return base64.b64encode(b"x" * 32).decode()


@pytest.fixture()
def frozen_now(monkeypatch: pytest.MonkeyPatch) -> Iterator[float]:
    """Freeze time.time for deterministic JWT/HMAC expiry tests."""
    import time

    fixed = 1_700_000_000.0
    monkeypatch.setattr(time, "time", lambda: fixed)
    yield fixed
