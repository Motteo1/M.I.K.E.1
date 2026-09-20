"""Unit tests for ``RealDockerExecutor`` (P4-T01, production executor).

Talks to a fake docker SDK client — no daemon, no containers. The assertions
pin the executor's contract: policy-free pass-through, outcome mapping, and
best-effort cleanup.
"""

from __future__ import annotations

import sys
import types
from typing import Any

import pytest

from services.docker_proxy.executor import BuildOutcome, RunOutcome


class _FakeContainers:
    """Container manager with a canned get/run/remove behavior."""

    def __init__(self, *, client: _FakeClient) -> None:
        self._client = client
        self.removed: list[str] = []

    def get(self, container_id: str) -> Any:
        if container_id == "ghost":
            raise self._client.docker.errors.NotFound("no such container")
        return types.SimpleNamespace(
            stop=lambda timeout=10: None,
            id=container_id,
        )

    def run(self, image: str, command: list[str], **kwargs: Any) -> Any:
        assert kwargs.get("network_disabled") is True, "§4.5: sandbox must be netless"
        self._client.last_run_kwargs = {"image": image, "command": command, **kwargs}
        return types.SimpleNamespace(
            id="abc123",
            wait=lambda timeout=None: {"StatusCode": 7},
            logs=lambda: b"line1\nline2\n",
            remove=lambda force=False: self.removed.append("abc123"),
        )


class _FakeImages:
    def __init__(self, *, client: _FakeClient) -> None:
        self._client = client

    def build(self, *, path: str, tag: str, rm: bool = False) -> tuple[Any, list[dict[str, str]]]:
        if self._client.build_should_fail:
            lines = [{"stream": "Step 1/2 : FROM scratch"}, {"error": "boom"}]
            raise self._client.docker.errors.BuildError("boom", lines)  # (reason, build_log)
        return object(), [{"stream": "Step 1/2 : FROM scratch"}, {"stream": "Successfully tagged"}]

    def push(self, repository: str, tag: str | None = None) -> Any:
        if self._client.push_should_fail:
            raise self._client.docker.errors.DockerException("registry unreachable")
        return object()


class _FakeClient:
    """Stand-in for ``docker.DockerClient``."""

    def __init__(self) -> None:
        self.docker = pytest.importorskip("docker")
        self.build_should_fail = False
        self.push_should_fail = False
        self.last_run_kwargs: dict[str, Any] | None = None
        self.containers = _FakeContainers(client=self)
        self.images = _FakeImages(client=self)


@pytest.fixture()
def executor(monkeypatch: pytest.MonkeyPatch) -> Any:
    import services.docker_proxy.real_executor as mod

    client = _FakeClient()

    class _RealShaped(mod.RealDockerExecutor):
        def __init__(self) -> None:  # bypass real client construction
            self._client = client  # test shim: bypass real client construction

    return _RealShaped()


# ── build ────────────────────────────────────────────────────────────────────


def test_build_success_maps_stream_logs(executor: Any) -> None:
    outcome = executor.build("/ctx", "img:1")
    assert isinstance(outcome, BuildOutcome)
    assert outcome.success is True
    assert outcome.image_tag == "img:1"
    assert outcome.logs == ["Step 1/2 : FROM scratch", "Successfully tagged"]


def test_build_failure_yields_failed_outcome_with_logs(executor: Any) -> None:
    executor._client.build_should_fail = True
    outcome = executor.build("/ctx", "img:1")
    assert outcome.success is False
    assert outcome.logs and "boom" in outcome.logs[-1]


def test_build_daemon_error_yields_failed_outcome(
    executor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docker

    def raise_daemon(*args: Any, **kwargs: Any) -> Any:
        raise docker.errors.DockerException("cannot connect to daemon")

    monkeypatch.setattr(type(executor._client.images), "build", raise_daemon)
    outcome = executor.build("/ctx", "img:1")
    assert outcome.success is False
    assert outcome.logs == ["build failed: cannot connect to daemon"]


# ── run ──────────────────────────────────────────────────────────────────────


def test_run_maps_exit_code_and_logs_and_cleans_up(executor: Any) -> None:
    outcome = executor.run("img:1", ["echo", "hi"], timeout_s=10.0)
    assert isinstance(outcome, RunOutcome)
    assert outcome.exit_code == 7
    assert outcome.logs == ["line1", "line2"]
    assert executor._client.containers.removed == ["abc123"]


def test_run_failure_returns_negative_exit_code(
    executor: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docker

    def raise_run(*args: Any, **kwargs: Any) -> Any:
        raise docker.errors.DockerException("out of memory")

    monkeypatch.setattr(type(executor._client.containers), "run", raise_run)
    outcome = executor.run("img:1", ["true"], timeout_s=5.0)
    assert outcome.exit_code == -1
    assert outcome.logs and "out of memory" in outcome.logs[0]


# ── stop / push ──────────────────────────────────────────────────────────────


def test_stop_returns_true_on_success_false_on_missing(executor: Any) -> None:
    assert executor.stop("abc123") is True
    assert executor.stop("ghost") is False


def test_push_returns_true_false_by_daemon_result(executor: Any) -> None:
    assert executor.push("registry.local/img:1") is True
    executor._client.push_should_fail = True
    assert executor.push("registry.local/img:1") is False


# ── import gate (missing SDK) ────────────────────────────────────────────────


def test_module_import_fails_fast_without_sdk(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the SDK absent, importing the module raises an actionable error."""
    real_docker = sys.modules.pop("docker", None)
    monkeypatch.setitem(sys.modules, "docker", None)  # None import → ModuleNotFoundError
    try:
        with pytest.raises(ModuleNotFoundError, match="runtime-docker"):
            import importlib

            importlib.reload(importlib.import_module("services.docker_proxy.real_executor"))
    finally:
        if real_docker is not None:
            sys.modules["docker"] = real_docker
