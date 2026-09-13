"""Shared fixtures: FastAPI TestClient with in-memory SQLite, JWT helpers."""

from __future__ import annotations

import os
import sys
import uuid

# Add services/ to path so api_gateway is importable
_services_dir = os.path.join(os.path.dirname(__file__), "..", "..", "services")
if _services_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_services_dir))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

# Force SQLite for unit tests before any model imports
os.environ["DATABASE_URL"] = "sqlite:///./.pytest-gateway.db"

from typing import TYPE_CHECKING  # noqa: E402

from mike_common.db import Base  # noqa: E402
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: E402, F401
from mike_common.security.jwt_manager import JWTManager  # noqa: E402
from mike_common.security.passwords import hash_password  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Iterator

TEST_DB_FILE = ".pytest-gateway.db"


def _fresh_engine() -> Iterator[None]:
    from pathlib import Path

    db = Path(TEST_DB_FILE)
    if db.exists():
        db.unlink()
    eng = create_engine(f"sqlite:///{TEST_DB_FILE}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    yield  # type: ignore[misc]
    eng.dispose()
    if db.exists():
        db.unlink()


@pytest.fixture()
def db_session() -> Iterator[Session]:
    """Provide a clean DB session per test."""
    from pathlib import Path

    db = Path(TEST_DB_FILE)
    if db.exists():
        db.unlink()
    eng = create_engine(f"sqlite:///{TEST_DB_FILE}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        eng.dispose()
        if db.exists():
            db.unlink()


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
    pub = key.public_key()  # type: ignore[attr-defined]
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
def client(db_session: Session, jwt_mgr: JWTManager) -> Iterator[TestClient]:
    """Create a TestClient wired to the test DB and test JWT keys."""
    from api_gateway.main import create_app

    app = create_app(
        db_session_factory=lambda: db_session,  # type: ignore[arg-type]
        jwt_manager=jwt_mgr,
    )
    with TestClient(app) as c:
        yield c


def create_user(session: Session, username: str = "testuser", password: str = "x" * 16) -> dict[str, str]:
    """Insert a test user and return credentials."""
    user_id = uuid.uuid4()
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


def get_auth_header(client: TestClient, username: str = "testuser", password: str = "x" * 16) -> dict[str, str]:
    """Login and return the Authorization header."""
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
