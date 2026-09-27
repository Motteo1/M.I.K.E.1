"""Hardened SQLAlchemy engine factory (robustness item 5).

Every Mike service builds its engine through :func:`create_hardened_engine`
so the durability invariants are enforced in exactly one place:

  - ``pool_pre_ping=True`` and a 30-minute ``pool_recycle`` — connections
    killed by a DB restart or an idle NAT/firewall timeout are recycled
    transparently instead of poisoning a request;
  - bounded ``pool_size``/``max_overflow`` so a request burst cannot open
    an unbounded number of database connections;
  - dialect-aware ``connect_args``: psycopg gets a bounded TCP
    ``connect_timeout`` (default 10s); sqlite gets
    ``check_same_thread=False`` (repo harness precedent) plus a
    ``busy_timeout`` (default 30s — the tests/integration precedent) and
    ``PRAGMA foreign_keys=ON`` applied per connection;
  - ``postgresql://`` URLs are rewritten to ``postgresql+psycopg://`` so
    driver selection is not call-site dependent;
  - a real-shaped PostgreSQL DSN requires explicit
    ``allow_real_postgres=True`` consent, so a leaked production URL can
    never be silently adopted by tests or one-off tooling;
  - TRANSIENT connect errors (driver-level connection refused/timeout/
    DNS failure, sqlite "unable to open database file") are retried with
    exponential backoff (0.5s → 1s → 2s, capped); auth failures,
    programming errors and constraint violations are never retried;
  - optional ``verify_connect=True`` boots with a probe query so a
    mis-configured service fails at process start, not on first request;
  - hardening guards: ``:memory:`` sqlite and custom ``poolclass`` /
    ``pool_pre_ping=False`` are rejected — the durability contract
    cannot be silently bypassed.
"""

from __future__ import annotations

import os
import sqlite3
import time
from typing import TYPE_CHECKING, Any

from sqlalchemy import URL, event, text
from sqlalchemy.engine import Engine, create_engine, make_url

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.pool.base import Pool

try:  # psycopg is optional at import time; postgres URLs fail actionably without it.
    import psycopg
except ImportError:  # pragma: no cover - exercised only on psycopg-less hosts
    psycopg = None  # type: ignore[assignment]  # canonical mypy conditional import

__all__ = [
    "DEFAULT_PG_CONNECT_TIMEOUT_S",
    "DEFAULT_POOL_RECYCLE_S",
    "DEFAULT_SQLITE_BUSY_TIMEOUT_S",
    "HardenedEngineError",
    "create_hardened_engine",
]

DEFAULT_SQLITE_BUSY_TIMEOUT_S = 30
DEFAULT_PG_CONNECT_TIMEOUT_S = 10
DEFAULT_POOL_RECYCLE_S = 1800  # 30 minutes; recycles silently-stale conns
DEFAULT_POOL_SIZE = 5
_MAX_OVERFLOW = 0

_MAX_RETRIES = 3
_BASE_BACKOFF_S = 0.5
_BACKOFF_CAP_S = 8.0

_SQLITE_TRANSIENT_MARKERS = (
    "unable to open database file",
    "connection timed out",
)


class HardenedEngineError(ValueError):
    """A requested engine configuration would bypass a hardening invariant."""


def _sleep_between_retries(seconds: float) -> None:
    """Indirection so tests can record the backoff schedule without sleeping."""

    time.sleep(seconds)


def _backoff_seconds(attempt: int) -> float:
    return float(min(_BACKOFF_CAP_S, _BASE_BACKOFF_S * (2 ** (attempt - 1))))


def _is_transient_connect_error(exc: BaseException) -> bool:
    """True only for errors worth retrying at connect time.

    psycopg: the driver raises its own ``OperationalError`` for
    connection-refused / timeout / DNS classes. Exact-type matching (not
    isinstance) keeps SQLSTATE subclasses like ``InvalidPassword`` (which
    derives from OperationalError in psycopg 3) permanently non-retryable.

    sqlite: only lock/open-window markers are transient; other
    ``OperationalError`` messages (e.g. "no such table") are bugs and
    must surface immediately.
    """
    if psycopg is not None and type(exc) is psycopg.OperationalError:
        return True
    return isinstance(exc, sqlite3.OperationalError) and any(
        marker in str(exc).lower() for marker in _SQLITE_TRANSIENT_MARKERS
    )


def _connect_with_retry(connect: Callable[..., Any], *cargs: Any, **cparams: Any) -> Any:
    """Run ``connect`` with bounded retries on transient errors only."""
    last_error: BaseException | None = None
    for attempt in range(1, _MAX_RETRIES + 2):
        try:
            return connect(*cargs, **cparams)
        except Exception as exc:
            if attempt > _MAX_RETRIES or not _is_transient_connect_error(exc):
                raise
            last_error = exc
            _sleep_between_retries(_backoff_seconds(attempt))
    raise last_error if last_error is not None else RuntimeError("unreachable retry loop")


def _env_seconds(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise HardenedEngineError(f"{name} must be an integer, got {raw!r}") from None
    if value <= 0:
        raise HardenedEngineError(f"{name} must be a positive number of seconds, got {value}")
    return value


def create_hardened_engine(
    url: str | URL,
    *,
    connect_args: dict[str, Any] | None = None,
    verify_connect: bool = False,
    allow_real_postgres: bool = False,
    pool_pre_ping: bool = True,
    poolclass: type[Pool] | None = None,
    **engine_kwargs: Any,
) -> Engine:
    """Build a hardened :class:`~sqlalchemy.engine.Engine`.

    Parameters
    ----------
    url:
        Database URL. ``postgresql://`` is rewritten to
        ``postgresql+psycopg://`` (runtime.py precedent).
    connect_args:
        Merged over the dialect hardening defaults (caller wins on clash).
    verify_connect:
        Probe the database with ``SELECT 1`` before returning; the probe
        shares the transient-retry budget.
    allow_real_postgres:
        Mandatory consent flag for real PostgreSQL DSNs — production
        services pass ``True``; tests/tooling must not silently connect.
    pool_pre_ping:
        Must stay ``True``; passing ``False`` is rejected.
    poolclass:
        Must stay ``None``; a custom pool is rejected.
    **engine_kwargs:
        Forwarded to SQLAlchemy's ``create_engine`` (e.g. ``future=True``).
    """
    url_obj: URL = url if isinstance(url, URL) else make_url(url)

    base_dialect = url_obj.drivername.split("+", 1)[0]
    is_postgres = base_dialect in {"postgresql", "postgres"}
    is_sqlite = base_dialect == "sqlite"
    if not (is_postgres or is_sqlite):
        raise HardenedEngineError(
            f"hardened engine factory only supports postgresql and sqlite URLs, "
            f"got {url_obj.drivername!r} ({url_obj!s})"
        )

    if is_postgres:
        if not allow_real_postgres:
            raise HardenedEngineError(
                f"refusing to build an engine for a real PostgreSQL DSN "
                f"({url_obj!s}) without allow_real_postgres=True consent — "
                f"tests and one-off tooling must not silently adopt "
                f"production database URLs"
            )
        if url_obj.drivername == "postgresql" or url_obj.drivername == "postgres":
            url_obj = url_obj.set(drivername="postgresql+psycopg")
    else:  # sqlite
        if ":memory:" in (url_obj.database or "") or url_obj.database in (None, ""):
            raise HardenedEngineError(
                f"hardened engines refuse in-memory sqlite ({url_obj!s} "
                f"resolves to :memory:); point Mike at a file-backed database"
            )

    if poolclass is not None:
        raise HardenedEngineError(
            "hardened engines use the default QueuePool; a custom poolclass "
            f"({poolclass.__name__}) would bypass the durability contract"
        )
    if pool_pre_ping is not True:
        raise HardenedEngineError(
            "hardened engines always run with pool_pre_ping=True; "
            "disabling it reintroduces stale-connection failures"
        )

    extra = dict(connect_args or {})
    if is_sqlite:
        busy_s = _env_seconds("MIKE_SQLITE_BUSY_TIMEOUT_S", DEFAULT_SQLITE_BUSY_TIMEOUT_S)
        hardened_connect_args: dict[str, Any] = {
            "check_same_thread": False,
            "timeout": busy_s,
            **extra,
        }
    else:
        hardened_connect_args = {
            "connect_timeout": DEFAULT_PG_CONNECT_TIMEOUT_S,
            **extra,
        }

    kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "pool_recycle": DEFAULT_POOL_RECYCLE_S,
        "pool_size": DEFAULT_POOL_SIZE,
        "max_overflow": _MAX_OVERFLOW,
        "connect_args": hardened_connect_args,
        **engine_kwargs,
    }
    try:
        engine = create_engine(url_obj, **kwargs)
    except ModuleNotFoundError as exc:
        raise HardenedEngineError(
            f"database driver not installed ({exc}); postgresql URLs require "
            "the psycopg package"
        ) from exc

    if is_sqlite:
        busy_s = _env_seconds("MIKE_SQLITE_BUSY_TIMEOUT_S", DEFAULT_SQLITE_BUSY_TIMEOUT_S)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn: Any, _record: object) -> None:
            cursor = dbapi_conn.cursor()
            try:
                cursor.execute(f"PRAGMA busy_timeout={busy_s * 1000}")
                cursor.execute("PRAGMA foreign_keys=ON")
            finally:
                cursor.close()

    # Wrap THIS engine's dialect connect so transient failures during pool
    # bootstrap, verify_connect and every future checkout are retried.
    original_connect: Callable[..., Any] = engine.dialect.connect
    dialect_any: Any = engine.dialect

    def _retrying_connect(*cargs: Any, **cparams: Any) -> Any:
        return _connect_with_retry(original_connect, *cargs, **cparams)

    dialect_any.connect = _retrying_connect

    if verify_connect:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    return engine
