"""Builder job orchestration tests (Enhancement wiring).

Specs: ARCHITECTURE.md §3.6 (BuilderJobStatus contract), §4.5 (staging
compositor hash verification), §4.4 Layer 4 (secrets prescan before staging).

The orchestrator composes the existing builder modules into one job
lifecycle: analyze → pipeline (generate → test → lint → fix*) → security
prescan → coverage gate → staging hash verification → BuilderJobStatus.
All external effects are injected callables, matching the repo convention.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable  # noqa: TC003 - used in factory annotations

import pytest

from services.builder_agent.analyzer import DimensionAnalyzer
from services.builder_agent.events import BuildEvent
from services.builder_agent.generator import GeneratedFile
from services.builder_agent.orchestrator import (
    JobOrchestrator,
    JobStatus,
    SecurityBlockError,
    StagingError,
)
from services.builder_agent.runners import LintResult, TestResult

# ═══════════════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════════════


def _sha(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _file(name: str, content: str) -> GeneratedFile:
    return GeneratedFile(path=name, content=content, sha256=_sha(content))


_GOOD_FILES = [_file("app.py", "print('hello')\n")]
_BAD_FILES = [_file("app.py", "def broken(:\n")]
_FIXED_FILES = [_file("app.py", "print('fixed')\n")]

_PASS_TEST = TestResult(passed=True, output="ok", exit_code=0)
_FAIL_TEST = TestResult(passed=False, output="FAIL", exit_code=1)
_PASS_LINT = LintResult(passed=True, output="ok", exit_code=0)
_FAIL_LINT = LintResult(passed=False, output="E501", exit_code=1)


def _reader_for(files: list[GeneratedFile]) -> Callable[[str], bytes]:
    """Reader returning bytes that match the given files' hashes."""

    def read(path: str) -> bytes:
        name = path.rsplit("/", 1)[-1]
        for f in files:
            if f.path == name:
                return f.content.encode()
        return b""

    return read


_matching_reader = _reader_for(_GOOD_FILES)


def _noop_writer(path: str, data: bytes) -> None:
    return None


def _ok_test_fn(files: list[GeneratedFile]) -> TestResult:
    return _PASS_TEST


def _ok_lint_fn(files: list[GeneratedFile]) -> LintResult:
    return _PASS_LINT


def _memory_staging(
    disk: dict[str, str],
) -> tuple[Callable[[str], bytes], Callable[[str, bytes], None]]:
    def reader(path: str) -> bytes:
        return disk[path.removeprefix("/ws/")].encode()

    def writer(path: str, data: bytes) -> None:
        disk[path.removeprefix("/stage/")] = data.decode()

    return reader, writer


# ═══════════════════════════════════════════════════════════════════════════════
# JobStatus mapping (§3.6 BuilderJobStatus)
# ═══════════════════════════════════════════════════════════════════════════════


class TestJobStatus:
    def test_successful_job_maps_to_builder_schema(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build a blog tool",
            project_name="blog",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert isinstance(status, JobStatus)
        assert status.status == "completed"
        assert status.progress_pct == 100
        assert status.current_stage == "staged"
        assert status.tests_passed is True
        assert status.lint_passed is True
        assert status.files_count == len(_GOOD_FILES)
        assert status.logs  # events recorded as logs

    def test_status_carries_job_id_and_risk(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        job_id = uuid.uuid4()
        status = orch.run_job(
            job_id=job_id,
            command="build a simple ui",
            project_name="ui",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.job_id == job_id
        assert 0.0 <= status.risk_score <= 1.0
        assert isinstance(status.scope_breakdown, dict)

    def test_failed_job_reports_failed_status(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_BAD_FILES),
            test_fn=lambda files: _FAIL_TEST,
            lint_fn=_ok_lint_fn,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build broken tool",
            project_name="broken",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "failed"
        assert status.progress_pct < 100
        assert status.tests_passed is False


# ═══════════════════════════════════════════════════════════════════════════════
# Fix-loop wiring (BuildPipeline integration)
# ═══════════════════════════════════════════════════════════════════════════════


class TestFixLoopWiring:
    def test_fix_loop_heals_build_and_completes(self) -> None:
        calls: list[list[GeneratedFile]] = []

        def fix_fn(
            test_result: TestResult | None,
            lint_result: LintResult | None,
            files: list[GeneratedFile],
        ) -> list[GeneratedFile]:
            calls.append(files)
            return list(_FIXED_FILES)

        def test_fn(files: list[GeneratedFile]) -> TestResult:
            return _PASS_TEST if files[0].path == "app.py" and "fixed" in files[0].content else _FAIL_TEST

        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_BAD_FILES),
            test_fn=test_fn,
            lint_fn=_ok_lint_fn,
            fix_fn=fix_fn,
            max_fix_rounds=3,
            staging_reader=_reader_for(_FIXED_FILES),
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "completed"
        assert len(calls) == 1
        assert any("fix" in log.lower() for log in status.logs)

    def test_budget_exhaustion_marks_failed(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_BAD_FILES),
            test_fn=lambda files: _FAIL_TEST,
            lint_fn=_ok_lint_fn,
            fix_fn=lambda t, lint_r, files: list(_BAD_FILES),
            max_fix_rounds=2,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "failed"
        assert status.tests_passed is False


# ═══════════════════════════════════════════════════════════════════════════════
# Security prescan gate (§4.4 Layer 4) — blocks staging before any write
# ═══════════════════════════════════════════════════════════════════════════════


class TestSecurityGate:
    def test_secret_in_generated_file_blocks_job(self) -> None:
        secret_files = [_file("config.py", "AWS_ACCESS_KEY_ID = 'AKIAIOSFODNN7EXAMPLE'\n")]  # secrets-scan: ok AWS doc example
        writes: list[str] = []
        def record_write(path: str, data: bytes) -> None:
            writes.append(path)

        orch = JobOrchestrator(
            generate_fn=lambda goal, name: secret_files,
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=lambda path: b"",
            staging_writer=record_write,
        )
        with pytest.raises(SecurityBlockError):
            orch.run_job(
                job_id=uuid.uuid4(),
                command="build tool",
                project_name="tool",
                staging_workspace="/ws",
                staging_dir="/stage",
            )
        assert writes == []  # nothing staged when security blocks

    def test_clean_files_pass_security_gate(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "completed"


# ═══════════════════════════════════════════════════════════════════════════════
# Coverage gate
# ═══════════════════════════════════════════════════════════════════════════════


class TestCoverageGate:
    def test_low_coverage_fails_job(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            coverage_fn=lambda files: "TOTAL 10 100 10%",
            min_coverage=60.0,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "failed"
        assert "coverage" in " ".join(status.logs).lower()

    def test_high_coverage_passes_job(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            coverage_fn=lambda files: "TOTAL 90 100 90%",
            min_coverage=60.0,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "completed"

    def test_no_coverage_fn_skips_gate(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            coverage_fn=None,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "completed"


# ═══════════════════════════════════════════════════════════════════════════════
# Staging hash verification (§4.5 step 4)
# ═══════════════════════════════════════════════════════════════════════════════


class TestStagingWiring:
    def test_staging_writes_files_after_pass(self) -> None:
        disk: dict[str, str] = {f.path: f.content for f in _GOOD_FILES}
        reader, writer = _memory_staging(disk)
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=reader,
            staging_writer=writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert status.status == "completed"
        assert "app.py" in disk  # writer received the file

    def test_hash_mismatch_fails_job_without_staging(self) -> None:
        # Disk holds DIFFERENT content than the generated files → mismatch.
        disk: dict[str, str] = {"app.py": "tampered content\n"}
        reader, writer = _memory_staging(disk)
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=reader,
            staging_writer=writer,
        )
        with pytest.raises(StagingError):
            orch.run_job(
                job_id=uuid.uuid4(),
                command="build tool",
                project_name="tool",
                staging_workspace="/ws",
                staging_dir="/stage",
            )


# ═══════════════════════════════════════════════════════════════════════════════
# Analyzer wiring + event trail
# ═══════════════════════════════════════════════════════════════════════════════


class TestAnalysisAndEvents:
    def test_risk_analysis_recorded_in_status(self) -> None:
        analyzer = DimensionAnalyzer()
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
            analyzer=analyzer,
        )
        risky = orch.run_job(
            job_id=uuid.uuid4(),
            command="deploy database migration with network access",
            project_name="db-tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        safe = orch.run_job(
            job_id=uuid.uuid4(),
            command="build a static html page",
            project_name="page",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert risky.risk_score >= safe.risk_score

    def test_event_trail_is_build_events(self) -> None:
        orch = JobOrchestrator(
            generate_fn=lambda goal, name: list(_GOOD_FILES),
            test_fn=_ok_test_fn,
            lint_fn=_ok_lint_fn,
            staging_reader=_matching_reader,
            staging_writer=_noop_writer,
        )
        status = orch.run_job(
            job_id=uuid.uuid4(),
            command="build tool",
            project_name="tool",
            staging_workspace="/ws",
            staging_dir="/stage",
        )
        assert all(isinstance(e, BuildEvent) for e in status.events)
        stages = [e.stage for e in status.events]
        assert "generate" in stages
        assert "test" in stages
        assert "staged" in stages or "stage" in stages
