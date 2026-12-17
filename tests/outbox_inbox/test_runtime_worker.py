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

# ── fakes ──────────────────────────────────────────────────────────────────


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


# ── one full cycle through main() ──────────────────────────────────────────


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


# ── construction helpers ─────────────────────────────────────────────────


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


# ── sanity: the send path flips the row (complements pipeline tests) ─────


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


# ── §8.1 event trigger: unprocessed inbox → in-process triage ───────────


@pytest.fixture()
def triage_engine() -> Any:
    """File-backed engine: the §8.1 trigger runs via asyncio.to_thread, and
    in-memory SQLite is per-thread — only a shared file DB is cross-thread."""
    from pathlib import Path

    db = Path(".pytest-outbox-triage.db")
    if db.exists():
        db.unlink()
    eng = create_engine(
        f"sqlite:///{db}", connect_args={"check_same_thread": False}
    )

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn: object, _record: object) -> None:
        cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()
    if db.exists():
        db.unlink()


def _seed_triage_user(engine: Any, user_id: str) -> None:
    from contextlib import suppress

    from sqlalchemy.exc import IntegrityError

    with engine.begin() as conn, suppress(IntegrityError):
        conn.execute(
            Base.metadata.tables["user"].insert().values(
                id=uuid.UUID(user_id),
                username=f"u{user_id[:8]}",
                password_hash="h",
                role="user",
            )
        )


def _seed_inbox_row(
    engine: Any,
    user_id: str,
    *,
    subject: str = "Status update",
    body_plain: str = "Please reply with the status today.",
    sender: str = "boss@corp.com",
) -> str:
    from datetime import UTC, datetime

    _seed_triage_user(engine, user_id)
    row_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            Base.metadata.tables["inbox_message"].insert().values(
                id=row_id,
                user_id=uuid.UUID(user_id),
                message_uid=uuid.uuid4().hex,
                sender=sender,
                recipients=["principal@mike.local"],
                subject=subject,
                body_plain=body_plain,
                received_at=datetime.now(UTC),
            )
        )
    return str(row_id)


def _triage_fakes(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> asyncio.Event:
    """One flush cycle (no mail), hermetic model config, then stop."""
    stop = asyncio.Event()

    def _flush(engine: Any, *, flusher: Any) -> dict[str, Any]:
        stop.set()  # one cycle, then exit
        return {"sent": 0, "failed": 0, "deferred": 0}

    monkeypatch.delenv("MIKE_OLLAMA_URL", raising=False)  # deterministic triage
    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: triage_engine)
    monkeypatch.setattr(runtime_worker, "_smtp_flusher", lambda: object())
    monkeypatch.setattr(runtime_worker, "flush_outbox", _flush)
    return stop


def test_event_triage_runs_at_threshold_and_creates_one_batch(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = str(uuid.uuid4())
    ids = [_seed_inbox_row(triage_engine, user) for _ in range(3)]
    stop = _triage_fakes(triage_engine, monkeypatch)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    inbox = Base.metadata.tables["inbox_message"]
    with triage_engine.connect() as conn:
        rows = conn.execute(
            inbox.select().where(inbox.c.id.in_([uuid.UUID(i) for i in ids]))
        ).fetchall()
    assert rows and all(row.processed for row in rows)
    assert all(row.triage_label for row in rows)  # §8.1 outcome persisted
    assert all(row.triaged_at is not None for row in rows)
    with triage_engine.connect() as conn:
        batches = conn.execute(
            Base.metadata.tables["approval_batch"].select()
        ).fetchall()
        audits = conn.execute(
            Base.metadata.tables["audit_log"].select().where(
                Base.metadata.tables["audit_log"].c.action == "inbox_triage.run"
            )
        ).fetchall()
    assert len(batches) == 1  # one batched review, not 3 separate decisions
    assert len(audits) == 1  # §4.7 audit row for the event run


def test_event_triage_waits_below_threshold(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = str(uuid.uuid4())
    for _ in range(2):  # < default threshold of 3 → cron stays authoritative
        _seed_inbox_row(triage_engine, user)
    stop = _triage_fakes(triage_engine, monkeypatch)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    with triage_engine.connect() as conn:
        pending = conn.execute(
            Base.metadata.tables["inbox_message"].select().where(
                Base.metadata.tables["inbox_message"].c.processed.is_(False)
            )
        ).fetchall()
        batches = conn.execute(
            Base.metadata.tables["approval_batch"].select()
        ).fetchall()
    assert len(pending) == 2
    assert batches == []


def test_event_triage_threshold_env_overrides(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = str(uuid.uuid4())
    _seed_inbox_row(triage_engine, user)
    monkeypatch.setenv("MIKE_TRIAGE_EVENT_THRESHOLD", "1")
    stop = _triage_fakes(triage_engine, monkeypatch)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    with triage_engine.connect() as conn:
        pending = conn.execute(
            Base.metadata.tables["inbox_message"].select().where(
                Base.metadata.tables["inbox_message"].c.processed.is_(False)
            )
        ).fetchall()
    assert pending == []


def test_event_triage_zero_disables_the_trigger(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = str(uuid.uuid4())
    for _ in range(3):
        _seed_inbox_row(triage_engine, user)
    monkeypatch.setenv("MIKE_TRIAGE_EVENT_THRESHOLD", "0")
    stop = _triage_fakes(triage_engine, monkeypatch)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    with triage_engine.connect() as conn:
        pending = conn.execute(
            Base.metadata.tables["inbox_message"].select().where(
                Base.metadata.tables["inbox_message"].c.processed.is_(False)
            )
        ).fetchall()
    assert len(pending) == 3  # cron/manual runs remain the only paths


def test_event_triage_is_scoped_per_user(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    for _ in range(3):
        _seed_inbox_row(triage_engine, alice)
    _seed_inbox_row(triage_engine, bob)  # below threshold → untouched
    stop = _triage_fakes(triage_engine, monkeypatch)

    asyncio.run(runtime_worker.main(stop, interval_s=3600))

    inbox = Base.metadata.tables["inbox_message"]
    with triage_engine.connect() as conn:
        alice_pending = conn.execute(
            inbox.select().where(
                inbox.c.user_id == uuid.UUID(alice),
                inbox.c.processed.is_(False),
            )
        ).fetchall()
        bob_pending = conn.execute(
            inbox.select().where(
                inbox.c.user_id == uuid.UUID(bob),
                inbox.c.processed.is_(False),
            )
        ).fetchall()
    assert alice_pending == []  # triaged
    assert len(bob_pending) == 1  # ownership-scoped: only Alice crossed 3


def test_event_triage_failure_never_kills_the_loop(
    triage_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = str(uuid.uuid4())
    for _ in range(3):
        _seed_inbox_row(triage_engine, user)
    stop = _triage_fakes(triage_engine, monkeypatch)

    def _boom(engine: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("triage exploded")

    import services.outbox_inbox.triage as triage_mod

    monkeypatch.setattr(triage_mod, "run_triage", _boom)
    asyncio.run(runtime_worker.main(stop, interval_s=3600))  # no raise

    with triage_engine.connect() as conn:
        pending = conn.execute(
            Base.metadata.tables["inbox_message"].select().where(
                Base.metadata.tables["inbox_message"].c.processed.is_(False)
            )
        ).fetchall()
    assert len(pending) == 3  # rows stay data, next cycle re-evaluates


def test_triage_event_threshold_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    for raw, expected in (("5", 5), ("0", 0), ("garbage", 3), ("-2", 3), ("", 3)):
        monkeypatch.setenv("MIKE_TRIAGE_EVENT_THRESHOLD", raw)
        assert runtime_worker._triage_event_threshold() == expected, raw
    monkeypatch.delenv("MIKE_TRIAGE_EVENT_THRESHOLD", raising=False)
    assert runtime_worker._triage_event_threshold() == 3


def test_unprocessed_inbox_counts_are_per_owner(triage_engine: Any) -> None:
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    for _ in range(3):
        _seed_inbox_row(triage_engine, alice)
    _seed_inbox_row(triage_engine, bob)
    counts = runtime_worker._unprocessed_inbox_by_user(triage_engine)
    assert counts == {alice: 3, bob: 1}
