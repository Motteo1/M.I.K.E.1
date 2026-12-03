"""Shared integration fixtures: FastAPI TestClients over one SQLite engine.

Wires REAL apps (API Gateway, Docker Proxy) to a real SQLite database with
all 42 tables, real JWT/HMAC security primitives, and the InMemory docker
executor.  External universes (LLM, Telegram, SMTP/IMAP) use the
testing-framework mocks per repo convention.

One engine/session is shared across the API-Gateway client and the
Docker-Proxy client inside a single test so cross-service flows (approval
row created via the gateway, consumed by the proxy token gate) observe
the same persisted rows.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

# Force the SQLite harness before any model imports (repo convention).
os.environ.setdefault("DATABASE_URL", "sqlite:///./.pytest-integration.db")

from fastapi.testclient import TestClient

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401
from mike_common.security.jwt_manager import JWTManager
from mike_common.security.passwords import hash_password
from mike_common.security.service_tokens import ServiceTokenMinter

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session

TEST_DB_FILE = Path("./.pytest-integration.db")
TEST_HMAC_SECRET = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # base64 32B  # secrets-scan: ok fake fixture


def _fresh_engine() -> Iterator[Engine]:
    if TEST_DB_FILE.exists():
        TEST_DB_FILE.unlink()
    eng = create_engine(
        f"sqlite:///{TEST_DB_FILE}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()
    if TEST_DB_FILE.exists():
        TEST_DB_FILE.unlink()


@pytest.fixture()
def engine() -> Iterator[Engine]:
    yield from _fresh_engine()


@pytest.fixture()
def session_factory(engine: Engine) -> Callable[[], Session]:
    factory: sessionmaker[Session] = sessionmaker(bind=engine, expire_on_commit=False)
    return factory


@pytest.fixture()
def db_session(session_factory: Callable[[], Session]) -> Iterator[Session]:
    session = session_factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture(scope="session")
def rsa_private_pem() -> bytes:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


@pytest.fixture(scope="session")
def rsa_public_pem(rsa_private_pem: bytes) -> bytes:
    from cryptography.hazmat.primitives import serialization

    key = serialization.load_pem_private_key(rsa_private_pem, password=None)
    pub = key.public_key()
    return pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )


@pytest.fixture()
def jwt_mgr(rsa_private_pem: bytes, rsa_public_pem: bytes) -> JWTManager:
    return JWTManager(
        private_key_pem=rsa_private_pem,
        public_key_pem=rsa_public_pem,
        access_ttl_seconds=900,
        refresh_ttl_seconds=7 * 24 * 3600,
        issuer="mike-api-gateway",
    )


@pytest.fixture()
def gateway_client(
    session_factory: Callable[[], Session], jwt_mgr: JWTManager
) -> Iterator[TestClient]:
    """Real API Gateway app over the shared SQLite engine."""
    from services.api_gateway.main import create_app

    app = create_app(db_session_factory=session_factory, jwt_manager=jwt_mgr)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def service_minter() -> ServiceTokenMinter:
    return ServiceTokenMinter(secret=TEST_HMAC_SECRET, window_seconds=60)


@pytest.fixture()
def proxy_client(
    session_factory: Callable[[], Session], service_minter: ServiceTokenMinter
) -> Iterator[TestClient]:
    """Real Docker Proxy app over the shared SQLite engine + InMemory executor."""
    from typing import cast

    from services.docker_proxy.executor import DockerExecutor, InMemoryExecutor
    from services.docker_proxy.main import create_app

    executor = InMemoryExecutor()
    app = create_app(
        db_session_factory=session_factory,
        service_minter=service_minter,
        executor=cast("DockerExecutor", executor),
    )
    app.state.executor = executor  # expose for assertions
    with TestClient(app) as c:
        yield c


INTEGRATION_PASSWORD = "integration-pass-123"  # secrets-scan: ok fake test fixture


def create_user(session: Session, username: str | None = None) -> dict[str, str]:
    """Insert a user row; returns credentials + id."""
    user_id = uuid.uuid4()
    username = username or f"integ-{uuid.uuid4().hex[:8]}"
    password = INTEGRATION_PASSWORD
    session.execute(
        Base.metadata.tables["user"].insert().values(
            id=user_id,
            username=username,
            password_hash=hash_password(password),
            totp_enabled=False,
            role="user",
        )
    )
    session.commit()
    return {"user_id": str(user_id), "username": username, "password": password}


def register_and_login(client: TestClient) -> dict[str, str]:
    """Register through the real endpoint and return an auth header."""
    username = f"integ-{uuid.uuid4().hex[:8]}"
    password = INTEGRATION_PASSWORD
    resp = client.post(
        "/auth/register", json={"username": username, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def jwt_sub(auth_header: dict[str, str]) -> str:
    """Extract the ``sub`` claim from a test-minted JWT (no verification)."""
    import base64
    import json

    token = auth_header["Authorization"].removeprefix("Bearer ")
    payload_b64 = token.split(".")[1]
    payload_b64 += "=" * (-len(payload_b64) % 4)
    claims = json.loads(base64.urlsafe_b64decode(payload_b64))
    sub = claims["sub"]
    assert isinstance(sub, str)
    return sub


def insert_approval(
    session: Session,
    *,
    action_type: str = "deploy_tool",
    tier: int = 2,
    status: str = "pending",
    approval_token_hash: str | None = None,
    requester: uuid.UUID | None = None,
) -> uuid.UUID:
    """Seed an approval_request row for cross-service flows.

    ``requester`` defaults to a throwaway service user; pass the acting
    user's id when the row must be visible to / approvable by that user.
    """
    if requester is None:
        requester = uuid.uuid4()
        session.execute(
            Base.metadata.tables["user"].insert().values(
                id=requester,
                username=f"svc-{uuid.uuid4().hex[:8]}",
                password_hash="x",
                totp_enabled=False,
                role="user",
            )
        )
    approval_id = uuid.uuid4()
    now = datetime.now(UTC)
    session.execute(
        Base.metadata.tables["approval_request"].insert().values(
            id=approval_id,
            requester=requester,
            actor_service="integration-test",
            action_type=action_type,
            summary="integration flow",
            diff="{}",
            risk_level="medium",
            risk_score=0.4,
            urgency_score=0.3,
            scope_score=0.2,
            tier=tier,
            tier_reasoning="integration test",
            context_profile="default_generic",
            expires_at=now + timedelta(hours=1),
            mfa_required=tier >= 3,
            status=status,
            approval_token_hash=approval_token_hash,
            created_at=now,
        )
    )
    session.commit()
    return approval_id
