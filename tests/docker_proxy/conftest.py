"""Shared fixtures for Docker Proxy API tests.

FastAPI TestClient + in-memory SQLite, mirroring the api_gateway pattern.
"""

from __future__ import annotations

import os
import sys

# Add services/ to path so docker_proxy and mike_common are importable
_services_dir = os.path.join(os.path.dirname(__file__), "..", "..", "services")
if _services_dir not in sys.path:
    sys.path.insert(0, os.path.abspath(_services_dir))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

os.environ.setdefault("DATABASE_URL", "sqlite:///./.pytest-dockerproxy.db")

from typing import TYPE_CHECKING, Any, cast  # noqa: E402

from mike_common.db import Base  # noqa: E402
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: E402, F401
from mike_common.security.service_tokens import ServiceTokenMinter  # noqa: E402

if TYPE_CHECKING:
    from collections.abc import Iterator

TEST_DB_FILE = ".pytest-dockerproxy.db"

# Base64-encoded 32-byte secret (same shape production uses).
TEST_HMAC_SECRET = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # secrets-scan: ok fake 32B test fixture


@pytest.fixture()
def db_session() -> Iterator[Session]:
    """Provide a clean DB session per test."""
    from pathlib import Path

    db = Path(TEST_DB_FILE)
    if db.exists():
        db.unlink()
    eng = create_engine(f"sqlite:///{TEST_DB_FILE}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: Any, _record: Any) -> None:
        cursor = dbapi_conn.cursor()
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


@pytest.fixture()
def service_minter() -> ServiceTokenMinter:
    return ServiceTokenMinter(secret=TEST_HMAC_SECRET, window_seconds=60)


@pytest.fixture()
def proxy(db_session: Session) -> object:
    """In-memory docker executor stub wired into the proxy app."""
    from services.docker_proxy.executor import InMemoryExecutor

    return InMemoryExecutor()


@pytest.fixture()
def client(
    db_session: Session,
    service_minter: ServiceTokenMinter,
    proxy: object,
) -> Iterator[TestClient]:
    """Create a TestClient wired to the test DB and test HMAC secret."""
    from services.docker_proxy.executor import (  # noqa: TC001 - runtime cast target
        DockerExecutor,
    )
    from services.docker_proxy.main import create_app

    app = create_app(
        db_session_factory=lambda: db_session,
        service_minter=service_minter,
        executor=cast("DockerExecutor", proxy),
    )
    with TestClient(app) as c:
        yield c


def svc_token_header(minter: ServiceTokenMinter, sender: str = "api-gateway") -> dict[str, str]:
    """Mint a valid service token and wrap it in headers."""
    token = minter.mint(sender=sender, audience="docker-proxy")
    return {"X-Service-Token": token}


def build_request_body(**overrides: object) -> dict[str, object]:
    """A valid POST /internal/docker/build body."""
    body: dict[str, object] = {
        "context_dir": "/workspace_out/job-1",
        "image_tag": "localhost:5000/mike/tool:abc123",
    }
    body.update(overrides)
    return body


def run_request_body(**overrides: object) -> dict[str, object]:
    """A valid POST /internal/docker/run-container body."""
    body: dict[str, object] = {
        "image": "localhost:5000/mike/tool:abc123",
        "cmd": ["pytest", "-q"],
        "timeout": 60,
        "network_disabled": True,
    }
    body.update(overrides)
    return body
