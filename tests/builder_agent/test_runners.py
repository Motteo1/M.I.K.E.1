"""Tests for the sandboxed test runner and lint runner.

Both runners shell out to subprocesses inside the sandbox (tmpfs
/workspace_out).  Tests use tiny well-formed snippets — no real
pytest/ruff installation is required because the runners accept an
injectable command factory.
"""

from __future__ import annotations

from collections.abc import Callable  # noqa: TC003 - used in factory annotations
from pathlib import Path  # noqa: TC003 - pytest fixture annotation
from typing import cast

from services.builder_agent.runners import LintResult, LintRunner, TestResult, TestRunner


def _ok_cmd_factory() -> Callable[..., object]:
    class _Proc:
        returncode = 0
        stdout = "5 passed in 0.01s"
        stderr = ""

    def _run(*args: object, **kwargs: object) -> object:
        return _Proc()

    return _run


def _fail_cmd_factory(fail_stdout: str = "2 failed") -> Callable[..., object]:
    class _Proc:
        returncode = 1
        stdout = fail_stdout
        stderr = "boom"

    def _run(*args: object, **kwargs: object) -> object:
        return _Proc()

    return _run


class TestTestRunner:
    def test_passing_suite(self, tmp_path: Path) -> None:
        runner = TestRunner(workspace=tmp_path, run_fn=_ok_cmd_factory())
        result = runner.run(timeout_s=30)
        assert isinstance(result, TestResult)
        assert result.passed is True
        assert result.exit_code == 0
        assert "5 passed" in result.output

    def test_failing_suite(self, tmp_path: Path) -> None:
        runner = TestRunner(workspace=tmp_path, run_fn=_fail_cmd_factory())
        result = runner.run(timeout_s=30)
        assert result.passed is False
        assert result.exit_code == 1

    def test_timeout_reported(self, tmp_path: Path) -> None:
        def _timeout_run(*args: object, **kwargs: object) -> object:
            raise TimeoutError("killed after timeout")

        runner = TestRunner(workspace=tmp_path, run_fn=_timeout_run)
        result = runner.run(timeout_s=5)
        assert result.passed is False
        assert result.timed_out is True

    def test_exception_reported(self, tmp_path: Path) -> None:
        def _boom(*args: object, **kwargs: object) -> object:
            raise RuntimeError("no interpreter")

        runner = TestRunner(workspace=tmp_path, run_fn=_boom)
        result = runner.run(timeout_s=5)
        assert result.passed is False
        assert result.timed_out is False
        assert "no interpreter" in result.output

    def test_command_targets_workspace(self, tmp_path: Path) -> None:
        captured: dict[str, object] = {}

        def _capture_run(cmd: list[str], *a: object, **k: object) -> object:
            captured["cmd"] = cmd
            class _P:
                returncode = 0
                stdout = ""
                stderr = ""
            return _P()

        runner = TestRunner(workspace=tmp_path, run_fn=_capture_run)
        runner.run(timeout_s=10)
        assert str(tmp_path) in " ".join(cast("list[str]", captured["cmd"]))


class TestLintRunner:
    def test_clean_lint(self, tmp_path: Path) -> None:
        runner = LintRunner(workspace=tmp_path, run_fn=_ok_cmd_factory())
        result: LintResult = runner.run(timeout_s=30)
        assert result.passed is True
        assert result.violation_count == 0

    def test_lint_violations_counted(self, tmp_path: Path) -> None:
        out = "app.py:1:1: F401 unused import\napp.py:2:5: E501 line too long\n"
        runner = LintRunner(workspace=tmp_path, run_fn=_fail_cmd_factory(fail_stdout=out))
        result = runner.run(timeout_s=30)
        assert result.passed is False
        assert result.violation_count == 2

    def test_lint_error_path(self, tmp_path: Path) -> None:
        def _boom(*args: object, **kwargs: object) -> object:
            raise RuntimeError("ruff missing")

        runner = LintRunner(workspace=tmp_path, run_fn=_boom)
        result = runner.run(timeout_s=5)
        assert result.passed is False
        assert result.violation_count == 0
        assert "ruff missing" in result.output
