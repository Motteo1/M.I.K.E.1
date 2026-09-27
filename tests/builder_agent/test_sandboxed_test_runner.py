"""Item 1 hardening: generated code must execute ONLY in proxy containers.

ARCHITECTURE.md §4.5 sandbox integrity: the Builder container has no docker
socket and no trust boundary over generated files — so the self-healing loop's
pytest invocation must run via the Docker Proxy's
``POST /internal/docker/run-container`` (network disabled, no volumes,
one-time approval token), never as a plain subprocess inside the Builder.

These tests lock the new ``SandboxedTestRunner`` / ``SandboxedLintRunner``:

  - every invocation goes through ``DockerProxyClient.run_test_container``
    with an approval token, ``network_disabled=True``, no volumes/network;
  - the client-side allowlist guards are preserved (localhost:5000 registry,
    approval token required) — attempts to sneak volumes/network fail locally;
  - results map back onto the existing ``TestResult``/``LintResult`` shapes
    (so ``BuildPipeline`` consumes them unchanged);
  - failures (proxy denied, transport error, timeout) surface as failed
    results, never as a local subprocess fallback;
  - the local ``TestRunner`` remains available for non-generated code (the
    builder's own tests) but is NOT used by the orchestrator for generated
    files.

Red-first: verified against the pre-Item-1 tree (no sandboxed runner module).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from services.builder_agent.docker_proxy import ProxyDeniedError, ProxyError
from services.builder_agent.generator import GeneratedFile
from services.builder_agent.runners import LintResult, TestResult
from services.builder_agent.sandboxed_runners import (
    SandboxedLintRunner,
    SandboxedTestRunner,
)

SECRET = "unit-test-secret-not-real"  # secrets-scan: ok fake fixture value, never used as a real credential


class _RecordingProxy:
    """Stands in for DockerProxyClient; records run-container calls."""

    def __init__(self, *, stdout: str = "", exit_code: int = 0, denied: bool = False,
                 transport_error: bool = False, timed_out: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self._stdout = stdout
        self._exit = exit_code
        self._denied = denied
        self._transport_error = transport_error
        self._timed_out = timed_out

    def run_test_container(
        self,
        *,
        image: str,
        cmd: list[str],
        timeout_s: float,
        volumes: list[dict[str, str]] | None = None,
        network: str | None = None,
        approval_token: str | None = None,
        approval_id: str | None = None,
    ) -> dict[str, Any]:
        self.calls.append({
            "image": image,
            "cmd": cmd,
            "timeout_s": timeout_s,
            "volumes": volumes,
            "network": network,
            "approval_token": approval_token,
        })
        if self._denied:
            raise ProxyDeniedError("proxy rejected the operation (403)")
        if self._transport_error:
            raise ProxyError("proxy request failed: connection refused")
        if self._timed_out:
            raise ProxyError("proxy request timed out after 30.0s")
        return {
            "container_id": "abc123",
            "exit_code": self._exit,
            "stdout": self._stdout,
            "stderr": "",
            "timed_out": False,
            "duration_ms": 12,
        }


import hashlib  # noqa: E402  (kept adjacent to its only consumer)


def _gen(path: str, content: str) -> GeneratedFile:
    return GeneratedFile(
        path=path,
        content=content,
        sha256=hashlib.sha256(content.encode()).hexdigest(),
    )


def _files(tmp_path: Path) -> list[GeneratedFile]:
    return [
        _gen("app.py", "def add(a, b):\n    return a + b\n"),
        _gen("test_app.py", "def test_add():\n    assert add(1, 2) == 3\n"),
    ]


def _writer(tmp_path: Path) -> Any:
    """Recording writer standing in for the orchestrator's staging_writer."""
    written: dict[str, bytes] = {}

    def write(path: str, payload: bytes) -> None:
        written[path] = payload
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)

    return write


def test_test_runner_routes_through_proxy(tmp_path: Path) -> None:
    proxy = _RecordingProxy(stdout="1 passed")
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="tok-123",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=30.0)

    assert isinstance(result, TestResult)
    assert result.passed is True
    assert result.exit_code == 0
    assert "1 passed" in result.output
    assert len(proxy.calls) == 1
    call = proxy.calls[0]
    assert call["image"].startswith("localhost:5000/")
    assert call["approval_token"] == "tok-123"
    assert call["volumes"] in (None, [])
    assert call["network"] is None


def test_test_runner_forbids_missing_approval_token(tmp_path: Path) -> None:
    proxy = _RecordingProxy()
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=10.0)
    assert result.passed is False
    assert proxy.calls == [], "must fail locally before any HTTP"


def test_test_runner_forbids_non_local_registry(tmp_path: Path) -> None:
    proxy = _RecordingProxy()
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="docker.io/library/python:3.12",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=10.0)
    assert result.passed is False
    assert proxy.calls == [], "registry guard must fire before any HTTP"


def test_test_runner_maps_proxy_denial_to_failed_result(tmp_path: Path) -> None:
    proxy = _RecordingProxy(denied=True)
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=10.0)
    assert result.passed is False
    assert "403" in result.output or "denied" in result.output.lower()
    assert result.exit_code is None


def test_test_runner_maps_transport_error_to_failed_result(tmp_path: Path) -> None:
    proxy = _RecordingProxy(transport_error=True)
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=10.0)
    assert result.passed is False
    assert result.exit_code is None
    assert "proxy request failed" in result.output


def test_test_runner_maps_timeout_to_timed_out_result(tmp_path: Path) -> None:
    proxy = _RecordingProxy(timed_out=True)
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=10.0)
    assert result.passed is False
    assert result.timed_out is True


def test_test_runner_nonzero_exit_is_failure(tmp_path: Path) -> None:
    proxy = _RecordingProxy(stdout="1 failed", exit_code=1)
    runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=10.0)
    assert result.passed is False
    assert result.exit_code == 1


def test_lint_runner_routes_through_proxy(tmp_path: Path) -> None:
    proxy = _RecordingProxy(stdout="app.py:1:1: E501 line too long", exit_code=1)
    runner = SandboxedLintRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/lint-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=20.0)

    assert isinstance(result, LintResult)
    assert result.passed is False  # ruff exits nonzero on violations
    assert result.violation_count == 1
    assert len(proxy.calls) == 1


def test_lint_runner_clean_output_passes(tmp_path: Path) -> None:
    proxy = _RecordingProxy(stdout="All checks passed!", exit_code=0)
    runner = SandboxedLintRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/lint-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = runner.run(timeout_s=20.0)
    assert result.passed is True
    assert result.violation_count == 0


def test_runners_never_fall_back_to_local_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Even if subprocess.run were callable in this module, no runner touches it."""
    def _boom(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("subprocess.run must not be called by sandboxed runners")

    monkeypatch.setattr("subprocess.run", _boom)
    proxy = _RecordingProxy(transport_error=True)
    test_runner = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        image="localhost:5000/builder/test-env:latest",
        approval_token="tok",
        files=_files(tmp_path),
        workspace_hint=str(tmp_path),
        writer=_writer(tmp_path),
    )
    result = test_runner.run(timeout_s=10.0)
    assert result.passed is False  # failed via proxy error, not subprocess


# ── Orchestrator wiring: local runners are rejected for generated files ──


def test_orchestrator_rejects_local_test_runner_instance() -> None:
    """Passing the in-builder subprocess TestRunner for generated files is a
    sandbox-integrity violation — the orchestrator must refuse at construction."""
    from services.builder_agent.orchestrator import JobOrchestrator
    from services.builder_agent.runners import LintRunner, TestRunner

    with pytest.raises(ValueError, match="proxy containers"):
        JobOrchestrator(
            generate_fn=lambda goal, name: [],
            test_fn=TestRunner(Path("/tmp")).run,  # type: ignore[arg-type]
            lint_fn=LintRunner(Path("/tmp")).run,  # type: ignore[arg-type]
            staging_reader=lambda p: b"",
            staging_writer=lambda p, b: None,
        )


def test_orchestrator_accepts_sandboxed_runner_fns() -> None:
    import uuid

    from services.builder_agent.orchestrator import JobOrchestrator

    proxy = _RecordingProxy(stdout="1 passed")
    files = _files(Path("/tmp"))
    sandboxed = SandboxedTestRunner(
        proxy=proxy,  # type: ignore[arg-type]
        approval_token="tok",
        files=files,
        workspace_hint="/workspace_out",
        writer=lambda p, b: None,
    )
    # The staging reader returns the CONTENT bytes of each file, keyed by the
    # workspace path the orchestrator probes (workspace/filename).
    contents = {f.path: f.content.encode() for f in files}
    orch = JobOrchestrator(
        generate_fn=lambda goal, name: list(files),
        test_fn=sandboxed.run,  # type: ignore[arg-type]
        lint_fn=lambda fs: LintResult(passed=True, exit_code=0, output=""),
        staging_reader=lambda p: contents[Path(p).name],
        staging_writer=lambda p, b: None,
    )
    status = orch.run_job(
        job_id=uuid.uuid4(),
        command="build a blog tool",
        project_name="blog",
        staging_workspace="/ws",
        staging_dir="/stage",
    )
    assert status.status == "completed"
