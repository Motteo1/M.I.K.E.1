"""Item 5: shared hardened DB engine factory (``mike_common.db.engine``).

Robustness-hardening item 5 (TASK_BOARD robustness record). One factory
builds every service engine so the invariants are enforced once:

  - ``pool_pre_ping=True`` and a 30-minute ``pool_recycle`` — connections
    killed by a DB restart or idle NAT timeout are recycled transparently
    instead of poisoning a request;
  - dialect-aware ``connect_args``: psycopg gets a bounded TCP
    ``connect_timeout``; sqlite gets ``check_same_thread=False`` (repo
    harness precedent) plus a 30s ``busy_timeout`` and
    ``PRAGMA foreign_keys=ON`` per connection (30s = tests/integration
    precedent);
  - URL rewrite ``postgresql://`` → ``postgresql+psycopg://`` (runtime.py
    precedent) so driver selection is not call-site dependent;
  - a real-shaped PostgreSQL DSN requires explicit
    ``allow_real_postgres=True`` consent, so a leaked production URL can
    never be silently adopted by tests or one-off tooling;
  - bounded retry with exponential backoff for TRANSIENT connect errors
    only — never for auth failures, programming errors, or constraint
    violations;
  - an optional boot-time ``verify_connect`` probe sharing the retry
    budget, so a mis-configured service fails at process start;
  - hardening guards: ``:memory:`` sqlite, custom ``poolclass`` and
    ``pool_pre_ping=False`` are rejected so the durability contract
    cannot be silently bypassed.

Assertions observe real boundaries: pool attributes are read from the
live pool, sqlite pragmas are read back with SQL, driver kwargs are
captured by patching the exact call SQLAlchemy makes (the sqlite
dialect's ``connect`` / module-level ``psycopg.connect``), and the retry
experiments run the REAL connect path scripted at that boundary. As per
SQLAlchemy's error-wrapping contract, driver-level connect errors surface
as ``sqlalchemy.exc.OperationalError`` with the raw driver error as
``.__cause__``.
"""

from __future__ import annotations

import sqlite3
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
import sqlalchemy.exc
from sqlalchemy import text
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite
from sqlalchemy.engine import Engine
from sqlalchemy.pool.impl import QueuePool

from mike_common.db.engine import (
    DEFAULT_PG_CONNECT_TIMEOUT_S,
    DEFAULT_POOL_RECYCLE_S,
    DEFAULT_SQLITE_BUSY_TIMEOUT_S,
    HardenedEngineError,
    create_hardened_engine,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


# ── helpers ───────────────────────────────────────────────────────────────


def _sqlite_file_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / f'{uuid.uuid4().hex}.db'}"


def _sqlite_db(tmp_path: Path, name: str) -> Path:
    return tmp_path / name


@pytest.fixture()
def connect_spy(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Record the kwargs SQLAlchemy hands the sqlite DBAPI boundary.

    Plain function (not a callable instance) so the monkeypatched class
    attribute binds as a method and receives the dialect as ``self``.
    """
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    original = SQLiteDialect_pysqlite.connect

    def spy(dialect: SQLiteDialect_pysqlite, *args: Any, **kwargs: Any) -> object:
        calls.append((args, dict(kwargs)))
        return original(dialect, *args, **kwargs)

    monkeypatch.setattr(SQLiteDialect_pysqlite, "connect", spy, raising=True)
    return SimpleNamespace(calls=calls, last_kwargs=lambda: calls[-1][1])


def _install_scripted_sqlite_connect(
    monkeypatch: pytest.MonkeyPatch, script: Callable[[int], object]
) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    """Patch the sqlite dialect connect with a scripted closure; return calls."""
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def scripted(dialect: SQLiteDialect_pysqlite, *args: Any, **kwargs: Any) -> object:
        calls.append((args, dict(kwargs)))
        return script(len(calls))

    monkeypatch.setattr(SQLiteDialect_pysqlite, "connect", scripted, raising=True)
    return calls


@pytest.fixture(autouse=True)
def _fast_backoff(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Make retry backoffs instant and record the intended schedule."""
    recorded: list[float] = []

    def fake_sleep(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr(
        "mike_common.db.engine._sleep_between_retries", fake_sleep, raising=True
    )
    return recorded


def _expect_pg_operational_error() -> Any:
    return sqlalchemy.exc.OperationalError


# ── constants & error type ───────────────────────────────────────────────


class TestContract:
    def test_default_busy_timeout_is_30_seconds(self) -> None:
        assert DEFAULT_SQLITE_BUSY_TIMEOUT_S == 30

    def test_default_pg_connect_timeout_is_10_seconds(self) -> None:
        assert DEFAULT_PG_CONNECT_TIMEOUT_S == 10

    def test_default_pool_recycle_is_30_minutes(self) -> None:
        assert DEFAULT_POOL_RECYCLE_S == 1800

    def test_error_is_valueerror(self) -> None:
        assert issubclass(HardenedEngineError, ValueError)


# ── SQLite engines ────────────────────────────────────────────────────────


class TestSqliteEngines:
    def test_returns_working_engine_that_executes_sql(self, tmp_path: Path) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            assert isinstance(engine, Engine)
            with engine.connect() as conn:
                assert conn.execute(text("SELECT 6 * 7")).scalar_one() == 42
        finally:
            engine.dispose()

    def test_pool_pre_ping_is_enabled(self, tmp_path: Path) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            assert engine.pool._pre_ping is True
        finally:
            engine.dispose()

    def test_pool_is_queuepool_zero_overflow_thirty_min_recycle(
        self, tmp_path: Path
    ) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            assert isinstance(engine.pool, QueuePool)
            assert engine.pool._max_overflow == 0
            assert engine.pool._recycle == DEFAULT_POOL_RECYCLE_S == 1800
        finally:
            engine.dispose()

    def test_sqlite_hardening_kwargs_reach_the_real_driver(
        self, tmp_path: Path, connect_spy: SimpleNamespace
    ) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            with engine.connect():
                pass
        finally:
            engine.dispose()
        kwargs = connect_spy.last_kwargs()
        assert kwargs["check_same_thread"] is False
        assert kwargs["timeout"] == 30

    def test_busy_timeout_pragma_actually_set(self, tmp_path: Path) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            with engine.connect() as conn:
                assert conn.execute(text("PRAGMA busy_timeout")).scalar_one() == 30_000
        finally:
            engine.dispose()

    def test_foreign_keys_pragma_enabled(self, tmp_path: Path) -> None:
        # Repo harness precedent (tests/conftest.py enables FK per connection).
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            with engine.connect() as conn:
                assert conn.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
        finally:
            engine.dispose()

    def test_busy_timeout_env_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MIKE_SQLITE_BUSY_TIMEOUT_S", "5")
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            with engine.connect() as conn:
                got = conn.execute(text("PRAGMA busy_timeout")).scalar_one()
            assert got == 5_000
        finally:
            engine.dispose()

    def test_invalid_busy_timeout_env_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("MIKE_SQLITE_BUSY_TIMEOUT_S", "banana")
        with pytest.raises(HardenedEngineError) as excinfo:
            create_hardened_engine(_sqlite_file_url(tmp_path))
        assert "MIKE_SQLITE_BUSY_TIMEOUT_S" in str(excinfo.value)

    def test_sqlite_url_not_mutated(self, tmp_path: Path) -> None:
        url = _sqlite_file_url(tmp_path)
        engine = create_hardened_engine(url)
        try:
            assert str(engine.url) == url
        finally:
            engine.dispose()


# ── hardening guards ─────────────────────────────────────────────────────


class TestHardeningGuards:
    def test_memory_sqlite_rejected(self) -> None:
        with pytest.raises(HardenedEngineError) as excinfo:
            create_hardened_engine("sqlite://")
        assert ":memory:" in str(excinfo.value)

    def test_named_memory_sqlite_rejected(self) -> None:
        with pytest.raises(HardenedEngineError):
            create_hardened_engine("sqlite+pysqlite:///:memory:")

    def test_custom_poolclass_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(HardenedEngineError):
            create_hardened_engine(_sqlite_file_url(tmp_path), poolclass=QueuePool)

    def test_disabling_pre_ping_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(HardenedEngineError):
            create_hardened_engine(_sqlite_file_url(tmp_path), pool_pre_ping=False)

    def test_unknown_dialect_rejected(self) -> None:
        with pytest.raises(HardenedEngineError) as excinfo:
            create_hardened_engine("mysql+pymysql://u:p@db/x")
        assert "mysql" in str(excinfo.value)


# ── postgres URL handling ────────────────────────────────────────────────


class TestPostgresUrlHandling:
    def test_real_postgres_dsn_requires_consent(self) -> None:
        with pytest.raises(HardenedEngineError) as excinfo:
            create_hardened_engine("postgresql://u:p@db:5432/mike")
        assert "allow_real_postgres" in str(excinfo.value)

    def test_consent_allows_building_without_connecting(self) -> None:
        engine = create_hardened_engine(
            "postgresql://u:p@127.0.0.1:1/mike", allow_real_postgres=True
        )
        try:
            assert engine.url.drivername == "postgresql+psycopg"
            assert engine.url.host == "127.0.0.1"
        finally:
            engine.dispose()

    def test_existing_psycopg_url_not_double_rewritten(self) -> None:
        engine = create_hardened_engine(
            "postgresql+psycopg://u:p@127.0.0.1:1/mike", allow_real_postgres=True
        )
        try:
            assert engine.url.drivername == "postgresql+psycopg"
        finally:
            engine.dispose()

    def test_pg_connect_timeout_reaches_the_driver(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, Any] = {}

        def fake_psycopg_connect(*args: Any, **kwargs: Any) -> None:
            captured.update(kwargs)
            raise psycopg.OperationalError("synthetic refused")

        monkeypatch.setattr(psycopg, "connect", fake_psycopg_connect, raising=True)
        with pytest.raises(_expect_pg_operational_error()):
            create_hardened_engine(
                "postgresql://u:p@127.0.0.1:1/mike",
                allow_real_postgres=True,
                verify_connect=True,
            )
        assert captured["connect_timeout"] == DEFAULT_PG_CONNECT_TIMEOUT_S == 10

    def test_pg_transient_exhaustion_propagates_after_four_attempts(
        self, monkeypatch: pytest.MonkeyPatch, _fast_backoff: list[float]
    ) -> None:
        attempts = {"n": 0}

        def always_refused(*args: Any, **kwargs: Any) -> None:
            attempts["n"] += 1
            raise psycopg.OperationalError("connection refused")

        monkeypatch.setattr(psycopg, "connect", always_refused, raising=True)
        with pytest.raises(_expect_pg_operational_error()):
            create_hardened_engine(
                "postgresql://u:p@127.0.0.1:1/mike",
                allow_real_postgres=True,
                verify_connect=True,
            )
        assert attempts["n"] == 4  # 1 try + 3 retries
        assert _fast_backoff == [0.5, 1.0, 2.0]

    def test_pg_auth_failure_is_not_retried(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        attempts = {"n": 0}

        def always_auth_fail(*args: Any, **kwargs: Any) -> None:
            attempts["n"] += 1
            raise psycopg.errors.InvalidPassword("password authentication failed")

        monkeypatch.setattr(psycopg, "connect", always_auth_fail, raising=True)
        with pytest.raises(_expect_pg_operational_error()) as excinfo:
            create_hardened_engine(
                "postgresql://u:p@127.0.0.1:1/mike",
                allow_real_postgres=True,
                verify_connect=True,
            )
        assert attempts["n"] == 1
        assert isinstance(excinfo.value.orig, psycopg.errors.InvalidPassword)

    def test_postgres_without_psycopg_installed_is_actionable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from sqlalchemy import create_engine as real_create_engine

        def rejecting_create_engine(url: Any, **kwargs: Any) -> Engine:
            if str(url).startswith("postgresql"):
                raise ModuleNotFoundError("No module named 'psycopg'")
            return real_create_engine(url, **kwargs)

        monkeypatch.setattr(
            "mike_common.db.engine.create_engine",
            rejecting_create_engine,
            raising=True,
        )
        with pytest.raises(HardenedEngineError) as excinfo:
            create_hardened_engine(
                "postgresql://u:p@db:5432/mike", allow_real_postgres=True
            )
        assert "psycopg" in str(excinfo.value)


# ── transient connect-error retry (sqlite, real dialect path) ─────────────


class TestTransientRetrySqlite:
    def test_transient_errors_retried_then_success(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _fast_backoff: list[float]
    ) -> None:
        attempts = {"n": 0}

        def script(attempt: int) -> object:
            attempts["n"] = attempt
            if attempt <= 2:
                raise sqlite3.OperationalError("unable to open database file")
            return sqlite3.connect(str(_sqlite_db(tmp_path, "retry.db")))

        calls = _install_scripted_sqlite_connect(monkeypatch, script)
        engine = create_hardened_engine(_sqlite_file_url(tmp_path), verify_connect=True)
        try:
            assert len(calls) == 3
            with engine.connect() as conn:
                assert conn.execute(text("SELECT 1")).scalar_one() == 1
            assert _fast_backoff == [0.5, 1.0]
        finally:
            engine.dispose()

    def test_retries_exhausted_raises_operational_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _fast_backoff: list[float]
    ) -> None:
        def script(attempt: int) -> object:
            raise sqlite3.OperationalError("unable to open database file")

        calls = _install_scripted_sqlite_connect(monkeypatch, script)
        with pytest.raises(_expect_pg_operational_error()) as excinfo:
            create_hardened_engine(_sqlite_file_url(tmp_path), verify_connect=True)
        assert len(calls) == 4  # 1 try + 3 retries
        assert _fast_backoff == [0.5, 1.0, 2.0]
        assert isinstance(excinfo.value.orig, sqlite3.OperationalError)

    @pytest.mark.parametrize(
        "message",
        ["unable to open database file", "connection timed out"],
        ids=["sqlite-open", "timeout"],
    )
    def test_transient_error_matrix_is_retried(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, message: str
    ) -> None:
        def script(attempt: int) -> object:
            if attempt == 1:
                raise sqlite3.OperationalError(message)
            return sqlite3.connect(str(_sqlite_db(tmp_path, f"mx-{attempt}.db")))

        calls = _install_scripted_sqlite_connect(monkeypatch, script)
        engine = create_hardened_engine(_sqlite_file_url(tmp_path), verify_connect=True)
        try:
            assert len(calls) == 2
        finally:
            engine.dispose()

    @pytest.mark.parametrize(
        ("error_factory", "expected"),
        [
            (
                lambda: sqlite3.OperationalError("no such table: x"),
                sqlalchemy.exc.OperationalError,
            ),
            (
                lambda: sqlite3.ProgrammingError("SQLite objects created in a thread"),
                sqlalchemy.exc.ProgrammingError,
            ),
        ],
        ids=["operational-nontransient", "programming"],
    )
    def test_non_transient_errors_never_retried(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        error_factory: Callable[[], Exception],
        expected: type[Exception],
    ) -> None:
        def script(attempt: int) -> object:
            raise error_factory()

        calls = _install_scripted_sqlite_connect(monkeypatch, script)
        with pytest.raises(expected):
            create_hardened_engine(_sqlite_file_url(tmp_path), verify_connect=True)
        assert len(calls) == 1


# ── verify_connect boot probe ────────────────────────────────────────────


class TestVerifyConnect:
    def test_false_by_default_never_connects(
        self, tmp_path: Path, connect_spy: SimpleNamespace
    ) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path))
        try:
            assert isinstance(engine, Engine)
            assert connect_spy.calls == []  # lazy: no connection attempted
        finally:
            engine.dispose()

    def test_true_probes_and_returns_working_engine(self, tmp_path: Path) -> None:
        engine = create_hardened_engine(_sqlite_file_url(tmp_path), verify_connect=True)
        try:
            with engine.connect() as conn:
                assert conn.execute(text("SELECT 1")).scalar_one() == 1
        finally:
            engine.dispose()


# ── kwargs pass-through and idempotence ──────────────────────────────────


class TestKwargsPassthrough:
    def test_caller_connect_args_merge_with_hardening(
        self, tmp_path: Path, connect_spy: SimpleNamespace
    ) -> None:
        engine = create_hardened_engine(
            _sqlite_file_url(tmp_path), connect_args={"timeout": 77}
        )
        try:
            with engine.connect():
                pass
        finally:
            engine.dispose()
        kwargs = connect_spy.last_kwargs()
        assert kwargs["timeout"] == 77  # caller override honoured
        assert kwargs["check_same_thread"] is False  # hardening preserved

    def test_two_engines_on_one_url_are_independently_hardened(
        self, tmp_path: Path
    ) -> None:
        url = _sqlite_file_url(tmp_path)
        e1 = create_hardened_engine(url)
        e2 = create_hardened_engine(url)
        try:
            assert e1.pool._pre_ping is True
            assert e2.pool._pre_ping is True
        finally:
            e1.dispose()
            e2.dispose()


# ── integration: runtime.py adopts the factory, behavior preserved ────────


class TestRuntimeAdoption:
    def test_runtime_build_engine_delegates_to_factory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import services.runtime as runtime

        secret_file = tmp_path / "database_url"
        secret_file.write_text("postgresql://u:p@db:5432/mike", encoding="utf-8")
        monkeypatch.setattr("services.runtime.RUN_SECRETS_DIR", tmp_path)

        calls: list[tuple[str, dict[str, Any]]] = []
        real_factory = create_hardened_engine

        def recording_factory(url: str, **kwargs: Any) -> Engine:
            calls.append((url, dict(kwargs)))
            return real_factory(url, **kwargs)

        # runtime imports the factory from the package at call time.
        monkeypatch.setattr(
            "mike_common.db.create_hardened_engine",
            recording_factory,
            raising=True,
        )

        engine = runtime._build_engine()
        try:
            assert calls and calls[0][0] == "postgresql://u:p@db:5432/mike"
            assert calls[0][1].get("allow_real_postgres") is True
            assert engine.url.drivername == "postgresql+psycopg"
        finally:
            engine.dispose()
