"""Sandboxed pytest/ruff runners — generated code executes ONLY via the proxy.

Item 1 hardening (§4.5 sandbox integrity). The Builder container has no
docker socket and generated files are untrusted input; running ``pytest``
as a plain subprocess inside the Builder would let generated code execute
with the Builder's own identity and network position. Instead, both runners
route through ``DockerProxyClient.run_test_container``:

  - network_disabled=True (proxy-enforced)
  - no volumes, no network modes (client-side guard preserved)
  - one-time approval token required (client-side guard preserved)
  - localhost:5000 registry only (client-side guard preserved)

Failure mapping: any proxy failure (denied / transport / timeout) becomes a
FAILED ``TestResult``/``LintResult`` — there is deliberately no local
subprocess fallback, so a proxy outage can never silently downgrade the
sandbox to in-container execution.

Workspace handoff: the generated files are staged to the builder workspace
via ``writer_fn`` (production: the hash-verified StagingCompositor path the
orchestrator already uses); the proxy's ``cmd`` operates on the staged path
inside the test container. Unit tests inject a no-op writer.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from services.builder_agent.runners import LintResult, TestResult

if TYPE_CHECKING:
    from services.builder_agent.docker_proxy import DockerProxyClient
    from services.builder_agent.generator import GeneratedFile

__all__ = ["SandboxedLintRunner", "SandboxedTestRunner"]

WriterFn = Callable[[str, bytes], None]

_VIOLATION_LINE = re.compile(r"^\S+?\.\w+:\d+:\d+: [A-Z]+[0-9]+ ")

_DEFAULT_TEST_IMAGE = "localhost:5000/builder/test-env:latest"
_DEFAULT_LINT_IMAGE = "localhost:5000/builder/lint-env:latest"


def _workspace_digest(files: list[GeneratedFile]) -> str:
    """Stable digest of the file set — becomes the staged workspace subpath."""
    joined = "".join(f"{f.path}:{f.sha256}" for f in sorted(files, key=lambda f: f.path))
    return hashlib.sha256(joined.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class _ProxyOutcome:
    ok: bool
    exit_code: int | None
    output: str
    timed_out: bool
    error: str | None = None


def _run_in_container(
    *,
    proxy: DockerProxyClient,
    image: str,
    approval_token: str,
    cmd: list[str],
    timeout_s: float,
) -> _ProxyOutcome:
    """One run-container call, with local guards honored before HTTP."""
    if not approval_token:
        return _ProxyOutcome(
            ok=False, exit_code=None, output="", timed_out=False,
            error="approval token required before any container run",
        )
    if not image.startswith("localhost:5000/"):
        return _ProxyOutcome(
            ok=False, exit_code=None, output="", timed_out=False,
            error=f"registry must be localhost:5000, got {image!r}",
        )
    try:
        response = proxy.run_test_container(
            image=image,
            cmd=cmd,
            timeout_s=timeout_s,
            approval_token=approval_token,
        )
    except Exception as exc:  # ProxyDeniedError / ProxyError / transport
        timed_out = "timed out" in str(exc).lower()
        return _ProxyOutcome(
            ok=False, exit_code=None, output=str(exc), timed_out=timed_out,
            error=str(exc),
        )
    return _ProxyOutcome(
        ok=int(response.get("exit_code", 1)) == 0,
        exit_code=response.get("exit_code"),
        output=f"{response.get('stdout', '')}{response.get('stderr', '')}",
        timed_out=bool(response.get("timed_out", False)),
    )


def _stage_files(
    files: list[GeneratedFile],
    *,
    writer: WriterFn,
    workspace_hint: str,
) -> str:
    """Write the file set under a digest-scoped subpath; returns the path."""
    root = f"{workspace_hint.rstrip('/')}/{_workspace_digest(files)}"
    for f in files:
        payload = f.content.encode()
        expected = hashlib.sha256(payload).hexdigest()
        if expected != f.sha256:
            raise ValueError(f"file hash mismatch for {f.path} — refusing to stage")
        writer(f"{root}/{f.path}", payload)
    return root


class SandboxedTestRunner:
    """pytest inside a network-disabled proxy container (Item 1)."""

    def __init__(
        self,
        *,
        proxy: DockerProxyClient,
        image: str = _DEFAULT_TEST_IMAGE,
        approval_token: str,
        files: list[GeneratedFile],
        workspace_hint: str = "/workspace_out",
        writer: WriterFn | None = None,
        python_bin: str = "python",
    ) -> None:
        self._proxy = proxy
        self._image = image
        self._approval_token = approval_token
        self._files = list(files)
        self._workspace_hint = workspace_hint
        self._writer: WriterFn = writer if writer is not None else _rejecting_writer
        self._python_bin = python_bin

    def run(self, timeout_s: float) -> TestResult:
        try:
            staged = _stage_files(
                self._files, writer=self._writer, workspace_hint=self._workspace_hint
            )
        except ValueError as exc:
            return TestResult(passed=False, exit_code=None, output=str(exc))

        cmd = [
            self._python_bin, "-m", "pytest",
            "-x", "-q", "--tb=short",
            staged,
        ]
        outcome = _run_in_container(
            proxy=self._proxy,
            image=self._image,
            approval_token=self._approval_token,
            cmd=cmd,
            timeout_s=timeout_s,
        )
        return TestResult(
            passed=outcome.ok,
            exit_code=outcome.exit_code,
            output=outcome.output if outcome.error is None else f"{outcome.error}\n{outcome.output}",
            timed_out=outcome.timed_out,
        )


class SandboxedLintRunner:
    """ruff inside a network-disabled proxy container (Item 1)."""

    def __init__(
        self,
        *,
        proxy: DockerProxyClient,
        image: str = _DEFAULT_LINT_IMAGE,
        approval_token: str,
        files: list[GeneratedFile],
        workspace_hint: str = "/workspace_out",
        writer: WriterFn | None = None,
        ruff_bin: str = "ruff",
    ) -> None:
        self._proxy = proxy
        self._image = image
        self._approval_token = approval_token
        self._files = list(files)
        self._workspace_hint = workspace_hint
        self._writer: WriterFn = writer if writer is not None else _rejecting_writer
        self._ruff_bin = ruff_bin

    def run(self, timeout_s: float) -> LintResult:
        try:
            staged = _stage_files(
                self._files, writer=self._writer, workspace_hint=self._workspace_hint
            )
        except ValueError as exc:
            return LintResult(passed=False, exit_code=None, output=str(exc))

        cmd = [self._ruff_bin, "check", staged]
        outcome = _run_in_container(
            proxy=self._proxy,
            image=self._image,
            approval_token=self._approval_token,
            cmd=cmd,
            timeout_s=timeout_s,
        )
        violations = sum(
            1 for line in outcome.output.splitlines() if _VIOLATION_LINE.match(line)
        )
        return LintResult(
            passed=outcome.ok,
            exit_code=outcome.exit_code,
            output=outcome.output if outcome.error is None else f"{outcome.error}\n{outcome.output}",
            violation_count=violations,
            timed_out=outcome.timed_out,
        )


def _rejecting_writer(path: str, payload: bytes) -> None:
    """Default writer: fail loudly if no staging seam was provided."""
    raise RuntimeError(
        "no staging writer configured — wire the orchestrator's "
        "staging_writer so generated files reach the workspace"
    )


def _violation_line(line: str) -> bool:
    return bool(_VIOLATION_LINE.match(line))


_ = Path  # re-exported for typing conveniences; keep import list stable
