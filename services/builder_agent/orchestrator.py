"""JobOrchestrator — wires the builder enhancements into one job lifecycle.

Composition (all side effects injected, repo convention):

    analyze (DimensionAnalyzer)                       → risk/scope for §3.6 status
    BuildPipeline.execute(...)                        → generate → test → lint → fix*
    SecurityPreScan.scan(files)                       → §4.4 Layer 4: block staging on secrets
    CoverageGate.evaluate(coverage_fn(files))         → optional min-coverage gate
    StagingCompositor.finalize(hashes, ws, stage)     → §4.5 step 4: hash-verified staging

The result maps onto the §3.6 ``BuilderJobStatus`` contract (job_id, status,
progress_pct, current_stage, risk_score, scope_breakdown, tests_passed,
lint_passed, files_count, logs) so the API GW can return it verbatim.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from services.builder_agent.analyzer import AnalysisResult, DimensionAnalyzer
from services.builder_agent.coverage import CoverageGate
from services.builder_agent.events import BuildEvent
from services.builder_agent.generator import GeneratedFile
from services.builder_agent.pipeline import DEFAULT_MAX_FIX_ROUNDS, BuildPipeline
from services.builder_agent.runners import LintResult, LintRunner, TestResult, TestRunner
from services.builder_agent.security import SecurityPreScan
from services.builder_agent.staging import HashMismatchError, StagingCompositor

if TYPE_CHECKING:
    import uuid

__all__ = ["JobOrchestrator", "JobStatus", "SecurityBlockError", "StagingError"]

GenerateFn = Callable[[str, str], list[GeneratedFile]]
TestFn = Callable[[list[GeneratedFile]], TestResult]
LintFn = Callable[[list[GeneratedFile]], LintResult]
FixFn = Callable[[TestResult | None, LintResult | None, list[GeneratedFile]], list[GeneratedFile]]
CoverageFn = Callable[[list[GeneratedFile]], str]
ReaderFn = Callable[[str], bytes]
WriterFn = Callable[[str, bytes], None]


class SecurityBlockError(RuntimeError):
    """§4.4 Layer 4: generated output contains a suspected secret."""


class StagingError(RuntimeError):
    """§4.5: builder-reported hashes do not match files on the builder workspace."""


@dataclass(slots=True)
class JobStatus:
    """Domain mirror of the §3.6 ``BuilderJobStatus`` schema."""

    job_id: uuid.UUID
    status: str
    progress_pct: int
    current_stage: str
    risk_score: float
    scope_breakdown: dict[str, list[str]]
    tests_passed: bool | None = None
    lint_passed: bool | None = None
    files_count: int = 0
    logs: list[str] = field(default_factory=list)
    events: list[BuildEvent] = field(default_factory=list)
    diff_manifest: dict[str, str] = field(default_factory=dict)

    def to_builder_schema(self) -> dict[str, Any]:
        """Map onto the §3.6 fields (logs = rendered events, newest last)."""
        return {
            "job_id": self.job_id,
            "status": self.status,
            "progress_pct": self.progress_pct,
            "current_stage": self.current_stage,
            "risk_score": self.risk_score,
            "scope_breakdown": self.scope_breakdown,
            "tests_passed": self.tests_passed,
            "lint_passed": self.lint_passed,
            "files_count": self.files_count,
            "logs": list(self.logs),
            "diff_manifest": dict(self.diff_manifest),
        }


def _event(stage: str, status: str, detail: str) -> BuildEvent:
    return BuildEvent(stage=stage, status=status, detail=detail)


class JobOrchestrator:
    """Single entry point: one user build request → staged, verified files."""

    def __init__(
        self,
        *,
        generate_fn: GenerateFn,
        test_fn: TestFn,
        lint_fn: LintFn,
        staging_reader: ReaderFn,
        staging_writer: WriterFn,
        fix_fn: FixFn | None = None,
        coverage_fn: CoverageFn | None = None,
        analyzer: DimensionAnalyzer | None = None,
        max_fix_rounds: int = DEFAULT_MAX_FIX_ROUNDS,
        min_coverage: float = 60.0,
    ) -> None:
        self._generate_fn = generate_fn
        self._test_fn = test_fn
        self._lint_fn = lint_fn
        self._staging_reader = staging_reader
        self._staging_writer = staging_writer
        # Item 1 (§4.5): generated code must never execute via the local
        # subprocess runners — the proxy-container runners only.
        for name, fn in (("test_fn", test_fn), ("lint_fn", lint_fn)):
            owner = getattr(fn, "__self__", None)
            if isinstance(owner, (TestRunner, LintRunner)):
                raise ValueError(
                    f"{name} is bound to the local subprocess {type(owner).__name__}; "
                    "generated code must execute in proxy containers — use "
                    "SandboxedTestRunner/SandboxedLintRunner (§4.5)"
                )
        self._coverage_fn = coverage_fn
        self._analyzer = analyzer or DimensionAnalyzer()
        self._pipeline = BuildPipeline(
            generate_fn=generate_fn,
            test_fn=test_fn,
            lint_fn=lint_fn,
            fix_fn=fix_fn,
            max_fix_rounds=max_fix_rounds,
        )
        self._security = SecurityPreScan()
        self._coverage_gate = CoverageGate(min_coverage=min_coverage)

    # ── public API ────────────────────────────────────────────────────────────

    def run_job(
        self,
        *,
        job_id: uuid.UUID,
        command: str,
        project_name: str,
        staging_workspace: str,
        staging_dir: str,
        urgency: str | None = None,
    ) -> JobStatus:
        events: list[BuildEvent] = []

        # 1. Analyze (§3.6 risk/scope for the approval engine).
        analysis: AnalysisResult = self._analyzer.analyze(command, project_name, urgency=urgency)
        events.append(_event("analyze", "completed", analysis.rationale))

        # 2. Build pipeline: generate → test → lint → (fix → test → lint)*.
        result = self._pipeline.execute(goal=command, project_name=project_name)
        events.extend(result.events)

        tests_passed = result.test_result.passed if result.test_result else None
        lint_passed = result.lint_result.passed if result.lint_result else None
        if not result.passed:
            events.append(_event("failed", "failed", "build pipeline failed"))
            return self._status(
                job_id, "failed", 60, "build", analysis, events, tests_passed, lint_passed, result
            )

        # 3. Security prescan (§4.4 Layer 4) — before any staging write.
        scan = self._security.scan(result.files)
        if not scan.clean:
            details = "; ".join(f"{f.file}:{f.line} {f.pattern}" for f in scan.findings)
            events.append(_event("stage", "failed", f"security prescan: {details}"))
            raise SecurityBlockError(f"generated files contain suspected secrets: {details}")

        # 4. Coverage gate (optional).
        if self._coverage_fn is not None:
            coverage = self._coverage_gate.evaluate(self._coverage_fn(result.files))
            events.append(
                _event(
                    "test",
                    "completed" if coverage.passed else "failed",
                    f"coverage {coverage.coverage_pct:.0f}% (min {coverage.min_coverage:.0f}%)",
                )
            )
            if not coverage.passed:
                events.append(_event("failed", "failed", "coverage below threshold"))
                return self._status(
                    job_id,
                    "failed",
                    75,
                    "coverage",
                    analysis,
                    events,
                    tests_passed,
                    lint_passed,
                    result,
                )

        # 5. Hash-verified staging (§4.5 step 4).
        hashes = {f.path: f.sha256 for f in result.files}
        try:
            staging = StagingCompositor(
                reader=self._staging_reader, writer=self._staging_writer
            ).finalize(hashes, staging_workspace, staging_dir)
        except HashMismatchError as exc:
            events.append(_event("stage", "failed", str(exc)))
            raise StagingError(str(exc)) from exc
        events.append(
            _event("stage", "completed", f"{staging.files_staged} file(s) staged hash-verified")
        )

        return self._status(
            job_id, "completed", 100, "staged", analysis, events, tests_passed, lint_passed, result
        )

    # ── internals ─────────────────────────────────────────────────────────────

    def _status(
        self,
        job_id: uuid.UUID,
        status: str,
        progress: int,
        stage: str,
        analysis: AnalysisResult,
        events: list[BuildEvent],
        tests_passed: bool | None,
        lint_passed: bool | None,
        result: Any,
    ) -> JobStatus:
        return JobStatus(
            job_id=job_id,
            status=status,
            progress_pct=progress,
            current_stage=stage,
            risk_score=analysis.risk_score,
            scope_breakdown=analysis.scope_breakdown.to_dict(),
            tests_passed=tests_passed,
            lint_passed=lint_passed,
            files_count=len(result.files),
            logs=[f"[{e.stage}/{e.status}] {e.detail}" for e in events],
            events=list(events),
            diff_manifest={f.path: f.sha256 for f in result.files},
        )
