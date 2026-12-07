"""Unit tests for the container runtime entrypoint (P4-T01).

The runtime is the process layer every container shares: secret resolution
(§4.8 Docker secrets), engine construction, JWT wiring, and CLI dispatch.
Tests inject fakes — no Docker daemon, no PostgreSQL, no real secrets.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI

if TYPE_CHECKING:
    from pathlib import Path

# ── secret resolution (§4.8) ─────────────────────────────────────────────────


def test_secret_prefers_docker_secret_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services.runtime import _secret

    secret_file = tmp_path / "my_secret"
    secret_file.write_text("  from-file  \n", encoding="utf-8")
    monkeypatch.setenv("MIKE_MY_SECRET", "from-env")
    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)

    assert _secret("my_secret") == "from-file"


def test_secret_falls_back_to_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services.runtime import _secret

    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)
    monkeypatch.setenv("MIKE_MY_SECRET", "from-env")

    assert _secret("my_secret") == "from-env"


def test_secret_missing_fails_fast_with_actionable_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services.runtime import _secret

    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)
    monkeypatch.delenv("MIKE_MY_SECRET", raising=False)

    with pytest.raises(SystemExit) as excinfo:
        _secret("my_secret")
    assert "/run/secrets/my_secret" in str(excinfo.value)
    assert "MIKE_MY_SECRET" in str(excinfo.value)


# ── database engine / session factory ────────────────────────────────────────


def test_build_engine_rewrites_psql_url_to_psycopg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.engine import Engine

    import services.runtime as runtime

    secret_file = tmp_path / "database_url"
    secret_file.write_text("postgresql://u:p@db:5432/mike", encoding="utf-8")
    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)

    engine = runtime._build_engine()
    try:
        assert isinstance(engine, Engine)
        assert engine.url.drivername == "postgresql+psycopg"
    finally:
        engine.dispose()


def test_build_session_factory_binds_the_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import services.runtime as runtime

    secret_file = tmp_path / "database_url"
    secret_file.write_text("postgresql://u:p@db:5432/mike", encoding="utf-8")
    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)

    factory = runtime._build_session_factory()
    assert factory.kw["bind"] is not None


# ── JWT wiring ───────────────────────────────────────────────────────────────


def _write_pem_secrets(tmp_path: Path) -> tuple[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    (tmp_path / "jwt_private_key").write_bytes(private_pem)
    (tmp_path / "jwt_public_key").write_bytes(public_pem)
    return "jwt_private_key", "jwt_public_key"


def test_build_jwt_manager_from_secret_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import services.runtime as runtime

    _write_pem_secrets(tmp_path)
    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)

    manager = runtime._build_jwt_manager()
    token = manager.issue_access(sub="user-1", role="user")
    claims = manager.verify_access(token)
    assert claims.sub == "user-1"


def test_build_jwt_manager_rejects_malformed_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import services.runtime as runtime

    (tmp_path / "jwt_private_key").write_text("not a pem", encoding="utf-8")
    (tmp_path / "jwt_public_key").write_text("not a pem", encoding="utf-8")
    monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)

    with pytest.raises(Exception) as excinfo:
        runtime._build_jwt_manager()
    assert str(excinfo.value)


# ── startup health endpoint ──────────────────────────────────────────────────


def test_add_startup_health_reports_service_name() -> None:
    from services.runtime import _add_startup_health

    app = FastAPI()
    _add_startup_health(app, "api_gateway")
    paths = app.openapi()["paths"]
    assert "/startup" in paths


# ── CLI dispatch ─────────────────────────────────────────────────────────────


def test_cli_rejects_unknown_service(capsys: pytest.CaptureFixture[str]) -> None:
    from services.runtime import main

    with pytest.raises(SystemExit):
        main(["api", "--service", "not_a_service"])


def test_cli_rejects_wrong_role_worker_service(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Keepalive-only services must refuse the worker role (P4-T02 roles)."""
    from services import runtime
    from services.runtime import main

    service = sorted(runtime.KEEPALIVE_SERVICES)[0]
    with pytest.raises(SystemExit) as excinfo:
        main(["worker", "--service", service])
    message = str(excinfo.value)
    assert "keepalive" in message or "worker" in message


def test_cli_rejects_wrong_role_api_service(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from services.runtime import main

    with pytest.raises(SystemExit) as excinfo:
        main(["api", "--service", "calendar_service"])
    assert "api" in str(excinfo.value)


def test_cli_rejects_traversal_service_name() -> None:
    from services.runtime import main

    with pytest.raises(SystemExit):
        main(["api", "--service", "../../etc/passwd"])


def test_worker_runs_main_until_stop_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worker runner loops main(stop) until SIGTERM/SIGINT set the event."""
    import services.runtime as runtime

    async def fake_main(stop: asyncio.Event, interval_s: int) -> None:
        await asyncio.sleep(0.05)
        stop.set()

    monkeypatch.setattr(
        "services.outbox_inbox.runtime_worker.main", fake_main, raising=False
    )

    assert runtime._run_worker("outbox_inbox", interval=30) == 0


def test_worker_main_receives_stop_and_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner passes a fresh stop Event plus --interval to main()."""
    import services.runtime as runtime

    seen: dict[str, object] = {}

    async def fake_main(stop: asyncio.Event, interval_s: int) -> None:
        seen["stop_is_event"] = isinstance(stop, asyncio.Event)
        seen["interval"] = interval_s
        stop.set()

    monkeypatch.setattr(
        "services.outbox_inbox.runtime_worker.main", fake_main, raising=False
    )

    assert runtime._run_worker("outbox_inbox", interval=7) == 0
    assert seen == {"stop_is_event": True, "interval": 7}


# ── API runner wiring (real factories, fake edge) ───────────────────────────


def _run_api_with_fakes(
    monkeypatch: pytest.MonkeyPatch, service: str, *, captured: dict[str, object]
) -> None:
    """Drive ``_run_api`` with the real app factory but fake uvicorn."""
    import uvicorn

    import services.runtime as runtime

    class FakeUvicorn:
        @staticmethod
        def run(app: object, host: str, port: int, log_level: str) -> None:
            captured["app"] = app
            captured["bind"] = (host, port)
            captured["log_level"] = log_level

    monkeypatch.setattr(uvicorn, "run", FakeUvicorn.run)
    fake_factory: Any = object()
    if service == "docker_proxy":
        # 32-byte secret, base64-encoded (ServiceTokenMinter contract)
        captured["secret"] = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # secrets-scan: ok fake test fixture
        monkeypatch.setattr(
            runtime, "_secret", lambda name: str(captured["secret"])
        )
        monkeypatch.setattr(runtime, "_build_session_factory", lambda: fake_factory)
    elif service == "api_gateway":
        # The gateway mints/receives internal HMAC tokens; give the runtime's
        # secret reader a valid 32-byte base64 key.
        captured["secret"] = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="  # secrets-scan: ok fake test fixture
        monkeypatch.setattr(
            runtime, "_secret", lambda name: str(captured["secret"])
        )
        monkeypatch.setattr(runtime, "_build_session_factory", lambda: fake_factory)
        monkeypatch.setattr(runtime, "_build_jwt_manager", lambda: fake_factory)
    else:  # debug_trace
        monkeypatch.setattr(runtime, "_build_session_factory", lambda: fake_factory)

    runtime._run_api(service, host="127.0.0.1", port=9443)


def test_run_api_gateway_wires_real_app(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    _run_api_with_fakes(monkeypatch, "api_gateway", captured=captured)

    from services.api_gateway.main import create_app

    app = captured["app"]
    assert isinstance(app, FastAPI)
    fake_factory: Any = object()
    expected = create_app(db_session_factory=fake_factory, jwt_manager=fake_factory)
    assert app.__class__ is expected.__class__
    assert captured["bind"] == ("127.0.0.1", 9443)


def test_run_debug_trace_wires_real_app(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    _run_api_with_fakes(monkeypatch, "debug_trace", captured=captured)

    from services.debug_trace.api import create_app

    app = captured["app"]
    assert isinstance(app, FastAPI)
    fake_factory: Any = object()
    expected = create_app(db_session_factory=fake_factory)
    assert app.__class__ is expected.__class__


def test_run_docker_proxy_wires_real_app_and_executor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}
    # The real executor pings the host daemon in __init__; substitute a stub
    # and assert the app received *our* instance (wiring, not daemon I/O).
    sentinel_executor = object()
    monkeypatch.setattr(
        "services.docker_proxy.real_executor.RealDockerExecutor",
        lambda: sentinel_executor,
    )
    _run_api_with_fakes(monkeypatch, "docker_proxy", captured=captured)

    from services.docker_proxy.main import create_app

    app = captured["app"]
    assert isinstance(app, FastAPI)
    fake_factory: Any = object()
    fake_minter: Any = object()
    fake_executor: Any = object()
    expected = create_app(
        db_session_factory=fake_factory,
        service_minter=fake_minter,
        executor=fake_executor,
    )
    assert app.__class__ is expected.__class__
    assert app.state.executor is sentinel_executor
    assert app.state.service_minter is not None
    assert captured["bind"] == ("127.0.0.1", 9443)
