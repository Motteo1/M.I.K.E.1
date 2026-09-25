"""P4-T02 process wiring tests: roles, allowlists, keepalive, API seams.

Every §1.2 container must resolve to a real, healthcheckable process:
API services build real FastAPI apps, workers expose ``main(stop, ...)``,
and keepalive services prove liveness until n8n callback wiring (P4-T07).
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path


# ── allowlist completeness ───────────────────────────────────────────────


def test_every_section_1_2_python_service_has_a_role() -> None:
    from services import runtime

    placed = {
        "api_gateway",
        "docker_proxy",
        "debug_trace",
        "knowledge_bank",
        "document_generator",
        "outbox_inbox",
        "search_notification",
        "telegram_bot",
        "self_diagnostic",
        "calendar_service",
        "knowledge_graph",
        "agent_planner",
        "builder_agent",
        "task_service",
        "analytics_service",
        "code_review",
    }
    covered = (
        set(runtime.API_SERVICES)
        | set(runtime.WORKER_SERVICES)
        | set(runtime.KEEPALIVE_SERVICES)
    )
    assert covered == placed, f"uncovered: {placed - covered}, extra: {covered - placed}"
    overlap = (
        set(runtime.API_SERVICES)
        & set(runtime.WORKER_SERVICES)
        | set(runtime.API_SERVICES)
        & set(runtime.KEEPALIVE_SERVICES)
        | set(runtime.WORKER_SERVICES)
        & set(runtime.KEEPALIVE_SERVICES)
    )
    assert not overlap, f"services in multiple roles: {overlap}"


def test_worker_modules_expose_main_stop() -> None:
    from services import runtime

    for service, module_name in runtime.WORKER_SERVICES.items():
        module = __import__(module_name, fromlist=["main"])
        main_fn = getattr(module, "main", None)
        assert callable(main_fn), f"{module_name} missing main()"
        sig = asyncio.iscoroutinefunction(main_fn)
        assert sig, f"{service} main must be async"


# ── keepalive role ───────────────────────────────────────────────────────


def test_keepalive_loop_exits_when_stop_is_set() -> None:
    from services.runtime import _keepalive_loop

    stop = asyncio.Event()

    async def scenario() -> int:
        stop.set()
        return await _keepalive_loop("task_service", 30, stop)

    assert asyncio.run(scenario()) == 0


def test_keepalive_runner_returns_zero() -> None:

    # _run_keepalive installs its own loop; drive it via the CLI seam instead.
    from services.runtime import main

    async def fake_loop(
        service: str, interval: int, stop: asyncio.Event
    ) -> int:
        stop.set()
        return 0

    import services.runtime as runtime

    original = runtime._keepalive_loop
    runtime._keepalive_loop = fake_loop
    try:
        assert main(["keepalive", "--service", "task_service"]) == 0
    finally:
        runtime._keepalive_loop = original


def test_cli_rejects_keepalive_for_worker_service() -> None:
    from services.runtime import main

    with pytest.raises(SystemExit):
        main(["keepalive", "--service", "outbox_inbox"])


def test_cli_rejects_worker_for_keepalive_service() -> None:
    from services.runtime import main

    with pytest.raises(SystemExit):
        main(["worker", "--service", "task_service"])


# ── knowledge-bank API seam ──────────────────────────────────────────────


class _FakeMinter:
    def verify(self, *, token: str, sender: str, audience: str) -> None:
        assert token and sender and audience


def _kb_deps(tmp_path: Path) -> Any:
    from services.knowledge_bank.api import KBApiDeps

    return KBApiDeps(
        session_factory=object(),
        engine=object(),
        collection=object(),
        kb_root=tmp_path / "kb",
        archive_root=tmp_path / "archive",
        staging_root=tmp_path / "staging",
        minter=_FakeMinter(),
    )


def test_kb_api_builds_with_expected_paths(tmp_path: Path) -> None:
    from services.knowledge_bank.api import create_app

    app = create_app(deps=_kb_deps(tmp_path))
    paths = set(app.openapi()["paths"])
    assert "/internal/kb/stage" in paths
    assert "/internal/kb/finalize" in paths
    assert "/internal/kb/search" in paths
    assert "/healthz" in paths


def test_kb_api_rejects_missing_service_token(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from services.knowledge_bank.api import create_app

    app = create_app(deps=_kb_deps(tmp_path))
    client = TestClient(app, raise_server_exceptions=False)
    res = client.post("/internal/kb/stage", json={})
    assert res.status_code == 401


# ── document-generator API seam ──────────────────────────────────────────


class _RegistryStub:
    """Duck-typed TemplateRegistry stub (id-typed for docgen create)."""

    def create(self, **_kw: Any) -> Any:
        class _T:
            id = "12345678-1234-1234-1234-123456789012"

        return _T()


class _GeneratorStub:
    """Duck-typed DocumentGenerator stub returning a path-bearing doc."""

    def generate(self, **_kw: Any) -> Any:
        class _D:
            path = "/tmp/out.html"  # nosec B108 - duck-typed stub value, never touches the filesystem

        return _D()


def test_docgen_api_builds_with_expected_paths() -> None:
    from services.document_generator.api import DocGenApiDeps, create_app

    deps = DocGenApiDeps(
        registry=_RegistryStub(), generator=_GeneratorStub(), minter=_FakeMinter()
    )
    app = create_app(deps=deps)
    paths = set(app.openapi()["paths"])
    assert "/internal/docgen/templates" in paths
    assert "/internal/docgen/generate" in paths
    assert "/healthz" in paths


def test_docgen_api_rejects_missing_service_token() -> None:
    from fastapi.testclient import TestClient

    from services.document_generator.api import DocGenApiDeps, create_app

    deps = DocGenApiDeps(
        registry=_RegistryStub(), generator=_GeneratorStub(), minter=_FakeMinter()
    )
    app = create_app(deps=deps)
    client = TestClient(app, raise_server_exceptions=False)
    res = client.post("/internal/docgen/templates", json={})
    assert res.status_code == 401


# ── worker loop smoke (fake edges) ───────────────────────────────────────


def test_search_worker_loop_exits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.search_notification import runtime_worker

    class _FakeQueue:
        def set_connected(self, connected: bool) -> None:
            pass

        @property
        def pending_count(self) -> int:
            return 0

    monkeypatch.setattr(runtime_worker, "_outbox_queue", lambda: _FakeQueue())

    class _FakeProbe:
        def check(self: Any) -> Any:
            class _R:
                connected = False

            return _R()

    import services.outbox_inbox.probe as probe_mod

    monkeypatch.setattr(probe_mod, "TcpConnectivityProbe", _FakeProbe)

    stop = asyncio.Event()

    async def scenario() -> None:
        stop.set()
        await runtime_worker.main(stop, interval_s=0)

    asyncio.run(scenario())


def test_calendar_worker_loop_exits_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.calendar_service import runtime_worker

    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: object())
    stop = asyncio.Event()

    async def scenario() -> None:
        stop.set()
        await runtime_worker.main(stop, interval_s=0)

    asyncio.run(scenario())


def test_selfdiag_worker_loop_exits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    from services.self_diagnostic import runtime_worker

    monkeypatch.setattr(runtime_worker, "_engine_for_worker", lambda: object())
    stop = asyncio.Event()

    async def scenario() -> None:
        stop.set()
        await runtime_worker.main(stop, interval_s=0)

    asyncio.run(scenario())
