"""Sandboxed pytest and ruff runners.

Both run inside the Builder container against tmpfs ``/workspace_out``.
The subprocess call is injectable (``run_fn``) so unit tests never need
a real pytest/ruff installation; production passes ``subprocess.run``.
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path  # noqa: TC003 - used in constructor signatures
from typing import Any

RunFn = Callable[..., Any]

_VIOLATION_LINE = re.compile(r"^\S+?\.\w+:\d+:\d+: [A-Z]+[0-9]+ ")


@dataclass(frozen=True)
class TestResult:
    passed: bool
    exit_code: int | None
    output: str
    timed_out: bool = False


@dataclass(frozen=True)
class LintResult:
    passed: bool
    exit_code: int | None
    output: str
    violation_count: int = 0
    timed_out: bool = False


class TestRunner:
    """Runs the generated project's test suite with a hard timeout."""

    def __init__(
        self,
        workspace: Path,
        *,
        run_fn: RunFn | None = None,
        python_bin: str = "python",
    ) -> None:
        self._workspace = workspace
        self._run = run_fn if run_fn is not None else subprocess.run
        self._python_bin = python_bin

    def run(self, timeout_s: float) -> TestResult:
        cmd = [
            self._python_bin, "-m", "pytest",
            "-x", "-q", "--tb=short",
            str(self._workspace),
        ]
        try:
            proc = self._run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
        except TimeoutError:
            return TestResult(passed=False, exit_code=None, output="", timed_out=True)
        except Exception as exc:
            return TestResult(passed=False, exit_code=None, output=str(exc), timed_out=False)

        output = f"{proc.stdout}{proc.stderr}"
        return TestResult(
            passed=proc.returncode == 0,
            exit_code=proc.returncode,
            output=output,
            timed_out=False,
        )


class LintRunner:
    """Runs ruff over the generated workspace with a hard timeout."""

    def __init__(
        self,
        workspace: Path,
        *,
        run_fn: RunFn | None = None,
        ruff_bin: str = "ruff",
    ) -> None:
        self._workspace = workspace
        self._run = run_fn if run_fn is not None else subprocess.run
        self._ruff_bin = ruff_bin

    def run(self, timeout_s: float) -> LintResult:
        cmd = [self._ruff_bin, "check", str(self._workspace)]
        try:
            proc = self._run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
        except TimeoutError:
            return LintResult(passed=False, exit_code=None, output="", timed_out=True)
        except Exception as exc:
            return LintResult(passed=False, exit_code=None, output=str(exc), timed_out=False)

        output = f"{proc.stdout}{proc.stderr}"
        violations = sum(1 for line in proc.stdout.splitlines() if _VIOLATION_LINE.match(line))
        return LintResult(
            passed=proc.returncode == 0,
            exit_code=proc.returncode,
            output=output,
            violation_count=violations,
            timed_out=False,
        )


def _is_violation_line(line: str) -> bool:
    """ruff diagnostic lines look like ``path.py:12:34: CODE message``."""
    return bool(_VIOLATION_LINE.match(line))
