"""Tests for the outbox/Inbox runtime worker loop (P4-T01).

The loop wires the §3.5 pipeline into a container process; tests inject a
fake probe/SMTP and an in-memory SQLite engine — no real sockets, no Docker.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import create_engine, event

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES  # noqa: F401  (registers tables)
from services.outbox_inbox import runtime_worker
from services.outbox_inbox.flusher import SmtpFlusher
from services.outbox_inbox.pipeline import flush_outbox as pipeline_flush
from services.outbox_inbox.probe import ProbeResult

# ── fakes ────────────────────────────────────────────────────────────────────


class _FakeProbe:
    def __init__(self, connected: bool) -> None:
        self._connected = connected

    def check(self) -> ProbeResult:
        return ProbeResult(connected=self._connected)


class _FakeSmtp:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, recipient: str, subject: str, body: str) -> None:
        self.sent.append((recipient, subject, body))


@pytest.fixture()
def worker_engine() -> Any:
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


def _seed_pending(engine: Engine, *, n: int = 1) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for _ in range(n):
        row_id = uuid.uuid4()
        ids.append(row_id)
        with engine.begin() as conn:
            conn.execute(
                Base.metadata.tables["outbox_message"]
                .insert()
                .values(
                    id=row_id,
                    user_id=uuid.uuid4(),
                    recipient="dest@example.com",
                    subject="Hello",
                    body="World",
                )
            )
    return ids


# ── one full cycle through main() ────────────────────────────────────────────


def test_main_sends_pending_mail_then_exits_on_stop(
    worker_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_pending(worker_engine)
    smtp = _FakeSmtp()
    flusher = SmtpFlusher(smtp_client=smtp, probe=_FakeProbe(True))
    stop = asyncio.Event()
    summaries: list[dict[str, Any]] = []

    real_flush = pipeline_flush

    def _flush(engine: Any, *, flusher: SmtpFlusher) -> dict[str, Any]:
        summary = real_flush(engine, flusher=flusher)
        summaries.append(summary)
        stop.set()  # one cycle, then exit
        return summary

    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: worker_engine)
    monkeypatch.setattr(runtime_worker, "_smtp_flusher", lambda: flusher)
    monkeypatch.setattr(runtime_worker, "flush_outbox", _flush)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    assert len(summaries) == 1
    assert summaries[0]["sent"] and not summaries[0]["deferred"]
    assert smtp.sent == [("dest@example.com", "Hello", "World")]


def test_main_probe_down_defers_without_consuming_attempts(
    worker_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed_pending(worker_engine)
    smtp = _FakeSmtp()
    flusher = SmtpFlusher(smtp_client=smtp, probe=_FakeProbe(False))
    stop = asyncio.Event()

    real_flush = pipeline_flush

    def _flush(engine: Any, *, flusher: SmtpFlusher) -> dict[str, Any]:
        summary = real_flush(engine, flusher=flusher)
        stop.set()  # one deferred cycle, then exit
        return summary

    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: worker_engine)
    monkeypatch.setattr(runtime_worker, "_smtp_flusher", lambda: flusher)
    monkeypatch.setattr(runtime_worker, "flush_outbox", _flush)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    assert smtp.sent == []
    with worker_engine.connect() as conn:
        row = conn.execute(
            Base.metadata.tables["outbox_message"].select().where(
                Base.metadata.tables["outbox_message"].c.id == ids[0]
            )
        ).fetchone()
    assert row is not None
    assert row.status == "pending"  # offline → deferred, attempt NOT consumed
    assert row.attempts == 0
    # §4.7: the deferral is data — one email.defer audit row
    with worker_engine.connect() as conn:
        audit = conn.execute(
            Base.metadata.tables["audit_log"].select().where(
                Base.metadata.tables["audit_log"].c.action == "email.defer"
            )
        ).fetchall()
    assert len(audit) == 1


def test_main_survives_cycle_errors(worker_engine: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stop = asyncio.Event()
    calls = {"n": 0}

    def _boom(engine: Any, *, flusher: Any) -> dict[str, Any]:
        calls["n"] += 1
        stop.set()
        raise RuntimeError("smtp exploded")

    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: worker_engine)
    monkeypatch.setattr(runtime_worker, "_smtp_flusher", lambda: object())  # never reached
    monkeypatch.setattr(runtime_worker, "flush_outbox", _boom)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))
    assert calls["n"] == 1  # error did not kill the loop; it exited via stop


def test_main_honors_interval_env_override(
    worker_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = asyncio.Event()
    seen: dict[str, Any] = {}

    async def fake_wait_for(awaitable: Any, timeout: float) -> None:
        seen["timeout"] = timeout
        awaitable.close()  # consume the real stop.wait() coroutine
        stop.set()

    monkeypatch.setenv("MIKE_FLUSH_INTERVAL_S", "77")
    monkeypatch.setattr(asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: worker_engine)
    monkeypatch.setattr(runtime_worker, "_smtp_flusher", lambda: object())
    monkeypatch.setattr(runtime_worker, "flush_outbox", lambda engine, *, flusher: {})

    asyncio.run(runtime_worker.main(stop, interval_s=3600))
    assert seen["timeout"] == 77


# ── construction helpers ─────────────────────────────────────────────────────


def test_smtp_flusher_built_from_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    import services.runtime as runtime

    monkeypatch.setattr(
        runtime,
        "_secret",
        lambda name: {"smtp_host": "smtp.test", "smtp_port": "2525"}[name],
    )
    flusher = runtime_worker._smtp_flusher()
    assert isinstance(flusher, SmtpFlusher)
    assert flusher._smtp._host == "smtp.test"  # type: ignore[attr-defined]
    assert flusher._smtp._port == 2525  # type: ignore[attr-defined]
    assert isinstance(flusher._probe, runtime_worker.TcpConnectivityProbe)  # type: ignore[attr-defined]


def test_engine_for_worker_delegates_to_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    import services.runtime as runtime

    monkeypatch.setattr(runtime, "_build_engine", lambda: sentinel)
    assert runtime_worker._engine_for_worker() is sentinel


def test_secret_smtp_client_sends_with_env_from(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
            captured["addr"] = (host, port, timeout)

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def sendmail(
            self, from_addr: str, to_addrs: list[str], msg: bytes
        ) -> None:
            captured["mail"] = (from_addr, to_addrs, msg)

    import smtplib

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("MIKE_SMTP_FROM", "mike@example.com")

    client = runtime_worker._SecretSmtpClient(host="smtp.test", port=2525)
    client.send("dest@example.com", "Subject line", "Body text")

    assert captured["addr"] == ("smtp.test", 2525, 30)
    from_addr, to_addrs, msg = captured["mail"]
    assert from_addr == "mike@example.com"
    assert to_addrs == ["dest@example.com"]
    assert b"Subject: Subject line" in msg
    assert b"Body text" in msg


def test_secret_smtp_client_default_from_addr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
            pass

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def sendmail(self, from_addr: str, to_addrs: list[str], msg: bytes) -> None:
            captured["from"] = from_addr

    import smtplib

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.delenv("MIKE_SMTP_FROM", raising=False)

    runtime_worker._SecretSmtpClient(host="smtp.test", port=2525).send(
        "dest@example.com", "S", "B"
    )
    assert captured["from"] == "mike@localhost"


# ── sanity: the send path flips the row (complements pipeline tests) ─────────


def test_sent_row_is_marked_sent_with_timestamp(worker_engine: Any) -> None:
    ids = _seed_pending(worker_engine)
    flusher = SmtpFlusher(smtp_client=_FakeSmtp(), probe=_FakeProbe(True))
    summary = pipeline_flush(worker_engine, flusher=flusher)

    assert summary["sent_ids"] == [str(ids[0])]
    assert summary["sent"] == 1
    with worker_engine.connect() as conn:
        row = conn.execute(
            Base.metadata.tables["outbox_message"].select().where(
                Base.metadata.tables["outbox_message"].c.id == ids[0]
            )
        ).fetchone()
    assert row is not None
    assert row.status == "sent"
    assert row.sent_at is not None
    sent_at = row.sent_at if row.sent_at.tzinfo else row.sent_at.replace(tzinfo=UTC)
    assert sent_at <= datetime.now(UTC)
