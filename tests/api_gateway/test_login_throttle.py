"""P6-T05 · Login brute-force protection (RED first).

The auth router had no failed-attempt tracking: ``/auth/login`` could be
brute-forced indefinitely. This contract locks:

- ``services/api_gateway/throttle.py`` — a pure ``LoginThrottle``: N failures
  inside the window lock the username for the lockout duration; a successful
  login clears the count; lockouts are per-username (one attacker cannot
  lock the Principal out by spraying a different name).
- The login endpoint enforces it: a locked username gets 429 with a
  ``Retry-After`` header EVEN IF the password is correct, and every lockout
  is audit-logged (``auth.lockout``).
- Thresholds are env-tunable (``MIKE_LOGIN_MAX_FAILURES``,
  ``MIKE_LOGIN_LOCKOUT_MINUTES``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from mike_common.db import Base
from tests.api_gateway.conftest import create_user

if TYPE_CHECKING:
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

MAX_FAILURES = 3
LOCKOUT_MINUTES = 10


@pytest.fixture()
def throttle_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MIKE_LOGIN_MAX_FAILURES", str(MAX_FAILURES))
    monkeypatch.setenv("MIKE_LOGIN_LOCKOUT_MINUTES", str(LOCKOUT_MINUTES))


def _login(client: TestClient, username: str, password: str) -> Any:
    return client.post("/auth/login", json={"username": username, "password": password})


# ── the pure throttle ────────────────────────────────────────────────────────


def test_throttle_module_exists() -> None:
    import importlib

    try:
        mod = importlib.import_module("services.api_gateway.throttle")
    except ModuleNotFoundError:
        pytest.skip("P6-T05 RED phase: throttle module not implemented yet")
    assert hasattr(mod, "LoginThrottle")


def _throttle() -> Any:
    from services.api_gateway.throttle import LoginThrottle

    return LoginThrottle(max_failures=MAX_FAILURES, lockout_minutes=LOCKOUT_MINUTES)


def test_lockout_after_threshold() -> None:
    throttle = _throttle()
    t0 = datetime.now(UTC)
    for i in range(MAX_FAILURES):
        assert not throttle.record_failure("admin", now=t0 + timedelta(seconds=i))
    locked, until = throttle.is_locked("admin", now=t0 + timedelta(minutes=1))
    assert locked, "threshold reached → locked"
    assert until is not None and until > t0


def test_lockout_expires() -> None:
    throttle = _throttle()
    t0 = datetime.now(UTC)
    for _ in range(MAX_FAILURES):
        throttle.record_failure("admin", now=t0)
    locked, _ = throttle.is_locked("admin", now=t0 + timedelta(minutes=LOCKOUT_MINUTES + 1))
    assert not locked, "lockout must expire"


def test_success_clears_failures() -> None:
    throttle = _throttle()
    t0 = datetime.now(UTC)
    for _ in range(MAX_FAILURES - 1):
        throttle.record_failure("admin", now=t0)
    throttle.record_success("admin")
    locked, _ = throttle.is_locked("admin", now=t0)
    assert not locked, "a successful login resets the counter"


def test_failures_outside_window_do_not_count() -> None:
    throttle = _throttle()
    t0 = datetime.now(UTC)
    for i in range(MAX_FAILURES - 1):
        throttle.record_failure("admin", now=t0 + timedelta(hours=i))
    # The window is 15 minutes by default: the first failure has aged out.
    throttle.record_failure("admin", now=t0 + timedelta(hours=24))
    locked, _ = throttle.is_locked("admin", now=t0 + timedelta(hours=24, seconds=1))
    assert not locked, "aged failures must not lock the account"


def test_usernames_are_isolated() -> None:
    throttle = _throttle()
    t0 = datetime.now(UTC)
    for _ in range(MAX_FAILURES):
        throttle.record_failure("victim", now=t0)
    locked, _ = throttle.is_locked("someone-else", now=t0)
    assert not locked, "lockout is per-username"


# ── endpoint enforcement ─────────────────────────────────────────────────────


def test_locked_username_gets_429_even_with_correct_password(
    client: TestClient, db_session: Session, throttle_env: None
) -> None:
    create_user(db_session, username="admin", password="correct-horse-battery")  # secrets-scan: ok fake test fixture
    for _ in range(MAX_FAILURES):
        resp = _login(client, "admin", "wrong-password-0000")
        assert resp.status_code == 401

    resp = _login(client, "admin", "correct-horse-battery")
    assert resp.status_code == 429, "a locked username must be refused even with the right password"
    assert "Retry-After" in resp.headers, "clients need the retry hint"
    body = resp.json()
    assert "locked" in body.get("detail", "").lower()


def test_lockout_is_audited(client: TestClient, db_session: Session, throttle_env: None) -> None:
    create_user(db_session, username="admin", password="correct-horse-battery")  # secrets-scan: ok fake test fixture
    for _ in range(MAX_FAILURES):
        _login(client, "admin", "wrong-password-0000")
    _login(client, "admin", "correct-horse-battery")  # triggers the lockout audit
    audits = db_session.execute(
        Base.metadata.tables["audit_log"].select().where(
            Base.metadata.tables["audit_log"].c.action == "auth.lockout"
        )
    ).fetchall()
    assert audits, "lockouts must be audited (§4.7)"


def test_healthy_login_still_works(
    client: TestClient, db_session: Session, throttle_env: None
) -> None:
    create_user(db_session, username="admin", password="correct-horse-battery")  # secrets-scan: ok fake test fixture
    resp = _login(client, "admin", "correct-horse-battery")
    assert resp.status_code == 200
    assert resp.json()["access_token"]
