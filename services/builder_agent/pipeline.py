"""BuildPipeline — iterative self-healing build loop (enhancement #1).

Orchestrates: generate → test → lint → (fix → test → lint)* → stage.

Each round: if test or lint fails, the fix_fn LLM receives the failure
output plus the current files and returns corrected files.  The pipeline
repeats until both pass or ``max_fix_rounds`` is exhausted.

All external calls (LLM generation, test runner, lint runner, fix LLM)
are injected as callables so the pipeline is fully unit-testable without
real subprocesses, Ollama, or Docker.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from services.builder_agent.events import EventStream
from services.builder_agent.generator import GeneratedFile
from services.builder_agent.runners import LintResult, TestResult

__all__ = ["BuildPipeline", "BuildResult"]

DEFAULT_MAX_FIX_ROUNDS = 3

GenerateFn = Callable[[str, str], list[GeneratedFile]]
TestFn = Callable[[Any], TestResult]
LintFn = Callable[[Any], LintResult]
FixFn = Callable[[TestResult, LintResult | None, list[GeneratedFile]], list[GeneratedFile]]


class BuildError(RuntimeError):
    """Build pipeline could not start or recover."""


@dataclass(slots=True)
class BuildResult:
    passed: bool
    files: list[GeneratedFile]
    events: list[Any]
    rounds: int
    rounds_exceeded: bool
    total_duration_ms: int
    test_result: TestResult | None = None
    lint_result: LintResult | None = None


class BuildPipeline:
    """Iterative build: generate → test/lint → fix → … → done or budget exhausted."""

    def __init__(
        self,
        *,
        generate_fn: GenerateFn,
        test_fn: TestFn,
        lint_fn: LintFn,
        fix_fn: FixFn | None = None,
        max_fix_rounds: int = DEFAULT_MAX_FIX_ROUNDS,
    ) -> None:
        self._generate_fn = generate_fn
        self._test_fn = test_fn
        self._lint_fn = lint_fn
        self._fix_fn = fix_fn
        self._max_fix_rounds = max_fix_rounds

    def execute(
        self,
        goal: str,
        *,
        project_name: str = "project",
        skip_lint: bool = False,
    ) -> BuildResult:
        stream = EventStream()
        start = time.monotonic()
        stream.emit("generate", "started", f"generating {project_name}")
        files = list(self._generate_fn(goal, project_name))
        stream.emit("generate", "completed", f"{len(files)} files")

        test_result = self._run_test(stream, files)
        lint_result = None if skip_lint else self._run_lint(stream, files)
        if test_result.passed and (skip_lint or (lint_result is not None and lint_result.passed)):
            stream.emit("done", "completed", "all checks passed")
            return self._result(True, files, stream, 0, False, start, test_result, lint_result)

        rounds = 0
        while rounds < self._max_fix_rounds:
            if self._fix_fn is None:
                stream.emit("fix", "failed", "no fix_fn configured")
                break
            stream.emit("fix", "started", f"round {rounds + 1}")
            files = list(self._fix_fn(test_result, lint_result, files))
            stream.emit("fix", "completed", f"round {rounds + 1} applied")

            test_result = self._run_test(stream, files)
            lint_result = None if skip_lint else self._run_lint(stream, files)
            if test_result.passed and (skip_lint or (lint_result is not None and lint_result.passed)):
                stream.emit("done", "completed", f"fixed after {rounds + 1} round(s)")
                return self._result(True, files, stream, rounds + 1, False, start, test_result, lint_result)
            rounds += 1

        stream.emit("failed", "failed", f"exhausted {self._max_fix_rounds} fix rounds")
        return self._result(
            False, files, stream, rounds, rounds >= self._max_fix_rounds, start, test_result, lint_result
        )

    def _run_test(self, stream: EventStream, files: list[GeneratedFile]) -> TestResult:
        stream.emit("test", "started", "running tests")
        result = self._test_fn(files)
        status = "completed" if result.passed else "failed"
        stream.emit("test", status, result.output[:200])
        return result

    def _run_lint(self, stream: EventStream, files: list[GeneratedFile]) -> LintResult:
        stream.emit("lint", "started", "running lint")
        result = self._lint_fn(files)
        status = "completed" if result.passed else "failed"
        stream.emit("lint", status, result.output[:200])
        return result

    def _result(
        self,
        passed: bool,
        files: list[GeneratedFile],
        stream: EventStream,
        rounds: int,
        rounds_exceeded: bool,
        start: float,
        test_result: TestResult | None = None,
        lint_result: LintResult | None = None,
    ) -> BuildResult:
        duration_ms = int((time.monotonic() - start) * 1000)
        return BuildResult(
            passed=passed,
            files=files,
            events=stream.timeline,
            rounds=rounds,
            rounds_exceeded=rounds_exceeded,
            total_duration_ms=duration_ms,
            test_result=test_result,
            lint_result=lint_result,
        )
