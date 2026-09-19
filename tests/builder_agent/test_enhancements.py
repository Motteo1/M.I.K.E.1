"""Builder Agent enhancements tests (8 features).

All scanners/runners/LLMs are injected (``run_fn`` seam) so tests exercise
the logic without real subprocesses, Ollama, or Docker.

Features tested:
1. BuildPipeline — iterative self-heal loop (generate → test → fix → …)
2. StagingCompositor — SHA-256 hash verification before staging
3. Manifest generation — requirements.txt / pyproject.toml / Dockerfile
4. Security pre-scan — hardcoded secrets + high-entropy strings
5. Incremental regeneration — diff-aware LLM regen
6. BuildEvent — structured progress stream
7. Rollback — revert to previous tool version
8. Coverage gate — reject builds below coverage threshold
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from services.builder_agent.generator import GeneratedFile
from services.builder_agent.runners import LintResult, TestResult

# ── Helpers ───────────────────────────────────────────────────────────────────

def _sha(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def _file(path: str, content: str) -> GeneratedFile:
    return GeneratedFile(path=path, content=content, sha256=_sha(content))


_PASS_TEST = TestResult(passed=True, exit_code=0, output="5 passed in 0.01s", timed_out=False)
_FAIL_TEST = TestResult(passed=False, exit_code=1, output="2 failed", timed_out=False)
_PASS_LINT = LintResult(passed=True, exit_code=0, output="", violation_count=0)
_FAIL_LINT_2 = LintResult(passed=False, exit_code=1, output="a.py:1:1: F401\nb.py:2:2: E501\n", violation_count=2)


# ═══════════════════════════════════════════════════════════════════════════════
# #6 — BuildEvent  (tested first because #1 depends on it)
# ═══════════════════════════════════════════════════════════════════════════════


class TestBuildEvent:
    def test_event_creation(self) -> None:
        from services.builder_agent.events import BuildEvent

        ev = BuildEvent(stage="generate", status="started", detail="calling LLM")
        assert ev.stage == "generate"
        assert ev.status == "started"
        assert ev.timestamp is not None  # auto-set

    def test_event_stages_literal(self) -> None:
        from services.builder_agent.events import VALID_STAGES, BuildEvent

        for stage in VALID_STAGES:
            ev = BuildEvent(stage=stage, status="started", detail="")
            assert ev.stage == stage

    def test_event_invalid_stage(self) -> None:
        from services.builder_agent.events import BuildEvent

        with pytest.raises(ValueError, match="stage"):
            BuildEvent(stage="mystery", status="started", detail="")

    def test_event_timeline_ordered(self) -> None:
        from services.builder_agent.events import BuildEvent

        stream: list[BuildEvent] = []
        for stage in ("generate", "test", "lint", "stage"):
            stream.append(BuildEvent(stage=stage, status="completed", detail="ok"))
        # timestamps should be monotonically non-decreasing
        for i in range(1, len(stream)):
            assert stream[i].timestamp >= stream[i - 1].timestamp


# ═══════════════════════════════════════════════════════════════════════════════
# #4 — Security pre-scan
# ═══════════════════════════════════════════════════════════════════════════════


class TestSecurityPreScan:
    def test_clean_file_passes(self) -> None:
        from services.builder_agent.security import SecurityPreScan

        scan = SecurityPreScan()
        files = [_file("app.py", "print('hello')\n")]
        result = scan.scan(files)
        assert result.clean is True
        assert result.findings == []

    def test_hardcoded_api_key_detected(self) -> None:
        from services.builder_agent.security import SecretFinding, SecurityPreScan

        src = 'API_KEY = "sk-1234567890abcdef1234567890abcdef"\n'  # secrets-scan: ok fake fixture
        scan = SecurityPreScan()
        result = scan.scan([_file("config.py", src)])
        assert result.clean is False
        assert len(result.findings) >= 1
        f = result.findings[0]
        assert isinstance(f, SecretFinding)
        assert f.file == "config.py"
        assert "api" in f.pattern.lower() or "key" in f.pattern.lower()

    def test_high_entropy_string_flagged(self) -> None:
        from services.builder_agent.security import SecurityPreScan

        # 48 random-looking base64 chars → high Shannon entropy
        high_entropy = "aB3kQ7xN2mW9pL5vR8yJ4dH6gT0cF1sE" * 2
        src = f'token = "{high_entropy}"\n'
        scan = SecurityPreScan(min_entropy=4.0)
        result = scan.scan([_file("auth.py", src)])
        assert result.clean is False

    def test_aws_key_pattern_detected(self) -> None:
        from services.builder_agent.security import SecurityPreScan

        src = 'aws_key = "AKIAIOSFODNN7EXAMPLE"\n'  # secrets-scan: ok AWS doc example
        scan = SecurityPreScan()
        result = scan.scan([_file("deploy.py", src)])
        assert result.clean is False
        assert any("AKIA" in f.matched for f in result.findings)

    def test_multiple_files_scanned(self) -> None:
        from services.builder_agent.security import SecurityPreScan

        files = [
            _file("ok.py", "x = 1\n"),
            _file("bad.py", 'SECRET = "mysecret123"\n'),
            _file("ok2.py", "y = 2\n"),
        ]
        result = SecurityPreScan().scan(files)
        assert result.clean is False
        assert len(result.findings) == 1
        assert result.findings[0].file == "bad.py"


# ═══════════════════════════════════════════════════════════════════════════════
# #3 — Manifest / dependency generation
# ═══════════════════════════════════════════════════════════════════════════════


class TestManifestGeneration:
    def test_requirements_from_imports(self) -> None:
        from services.builder_agent.manifest import generate_manifest

        files = [
            _file("app/main.py", "import fastapi\nimport pydantic\nprint('hi')\n"),
        ]
        manifest = generate_manifest(files)
        req_file = next((f for f in manifest if f.path == "requirements.txt"), None)
        assert req_file is not None
        assert "fastapi" in req_file.content.lower()
        assert "pydantic" in req_file.content.lower()

    def test_requirements_deduplicated(self) -> None:
        from services.builder_agent.manifest import generate_manifest

        files = [
            _file("a.py", "import json\nimport os\n"),
            _file("b.py", "import json\nimport sys\n"),
        ]
        manifest = generate_manifest(files)
        reqs = [f for f in manifest if f.path == "requirements.txt"]
        # stdlib-only → no requirements.txt generated
        assert reqs == []

    def test_pyproject_toml_generated(self) -> None:
        from services.builder_agent.manifest import generate_manifest

        files = [_file("app.py", "import flask\nprint('hello')\n")]
        manifest = generate_manifest(files)
        pyproject = next((f for f in manifest if f.path == "pyproject.toml"), None)
        assert pyproject is not None
        assert "flask" in pyproject.content.lower()
        assert "[build-system]" in pyproject.content or "build-system" in pyproject.content

    def test_dockerfile_generated(self) -> None:
        from services.builder_agent.manifest import generate_manifest

        files = [_file("app.py", "print('hi')\n")]
        manifest = generate_manifest(files)
        dockerfile = next((f for f in manifest if f.path == "Dockerfile"), None)
        assert dockerfile is not None
        assert "FROM" in dockerfile.content

    def test_existing_requirements_not_duplicated(self) -> None:
        from services.builder_agent.manifest import generate_manifest

        files = [
            _file("requirements.txt", "requests==2.31.0\n"),
            _file("app.py", "import requests\nimport flask\n"),
        ]
        manifest = generate_manifest(files)
        reqs = [f for f in manifest if f.path == "requirements.txt"]
        # user-provided requirements.txt already exists → manifest skips it
        assert reqs == []
        # pyproject.toml IS generated since it doesn't exist yet
        pyprojects = [f for f in manifest if f.path == "pyproject.toml"]
        assert len(pyprojects) == 1
        assert "flask" in pyprojects[0].content.lower()

    def test_non_python_files_ignored_for_imports(self) -> None:
        from services.builder_agent.manifest import generate_manifest

        files = [_file("README.md", "# Hello\n")]
        manifest = generate_manifest(files)
        reqs = [f for f in manifest if f.path == "requirements.txt"]
        assert reqs == []  # no Python → no requirements


# ═══════════════════════════════════════════════════════════════════════════════
# #8 — Coverage gate
# ═══════════════════════════════════════════════════════════════════════════════


class TestCoverageGate:
    def test_passes_above_threshold(self) -> None:
        from services.builder_agent.coverage import CoverageGate

        gate = CoverageGate(min_coverage=60.0)
        result = gate.evaluate("TOTAL   100    10    90%")
        assert result.passed is True
        assert result.coverage_pct == pytest.approx(90.0)

    def test_fails_below_threshold(self) -> None:
        from services.builder_agent.coverage import CoverageGate

        gate = CoverageGate(min_coverage=80.0)
        result = gate.evaluate("TOTAL   200   160    20%")
        assert result.passed is False
        assert result.coverage_pct == pytest.approx(20.0)

    def test_no_coverage_data(self) -> None:
        from services.builder_agent.coverage import CoverageGate

        gate = CoverageGate(min_coverage=60.0)
        result = gate.evaluate("no coverage data")
        assert result.passed is False
        assert result.coverage_pct == 0.0

    def test_default_threshold_60(self) -> None:
        from services.builder_agent.coverage import CoverageGate

        gate = CoverageGate()
        assert gate.min_coverage == 60.0

    def test_fraction_style_coverage(self) -> None:
        from services.builder_agent.coverage import CoverageGate

        gate = CoverageGate(min_coverage=50.0)
        result = gate.evaluate("TOTAL   50    20    60%")
        assert result.passed is True


# ═══════════════════════════════════════════════════════════════════════════════
# #1 — BuildPipeline (iterative self-healing loop)
# ═══════════════════════════════════════════════════════════════════════════════


class TestBuildPipeline:
    def test_happy_path_no_fixes_needed(self) -> None:
        """generate → test pass → lint pass → done, 0 fix rounds."""
        from services.builder_agent.pipeline import BuildPipeline

        files = [_file("app.py", "print('hello')\n")]
        pipeline = BuildPipeline(
            generate_fn=lambda goal, name: files,
            test_fn=lambda workspace: _PASS_TEST,
            lint_fn=lambda workspace: _PASS_LINT,
        )
        result = pipeline.execute("Build a hello app", project_name="hello")
        assert result.passed is True
        assert result.rounds == 0
        assert result.files == files
        assert result.events[-1].stage == "done"

    def test_self_heal_on_test_failure(self) -> None:
        """generate → test fail → fix → test pass → done, 1 fix round."""
        from services.builder_agent.pipeline import BuildPipeline

        bad_files = [_file("app.py", "print('hello')\n")]
        fixed_files = [_file("app.py", "print('hello world')\n")]
        call_count = [0]

        def test_fn(workspace: object) -> TestResult:
            call_count[0] += 1
            return _PASS_TEST if call_count[0] > 1 else _FAIL_TEST

        pipeline = BuildPipeline(
            generate_fn=lambda goal, name: bad_files,
            test_fn=test_fn,
            lint_fn=lambda workspace: _PASS_LINT,
            fix_fn=lambda test_r, lint_r, files: fixed_files,
        )
        result = pipeline.execute("Build app", project_name="app")
        assert result.passed is True
        assert result.rounds == 1
        assert result.files == fixed_files

    def test_max_rounds_exceeded(self) -> None:
        """All rounds fail → rounds_exceeded flag."""
        from services.builder_agent.pipeline import BuildPipeline

        pipeline = BuildPipeline(
            generate_fn=lambda goal, name: [_file("x.py", "x")],
            test_fn=lambda ws: _FAIL_TEST,
            lint_fn=lambda ws: _PASS_LINT,
            fix_fn=lambda t, lint_r, f: [_file("x.py", "x")],
            max_fix_rounds=2,
        )
        result = pipeline.execute("broken", project_name="broken")
        assert result.passed is False
        assert result.rounds_exceeded is True
        assert result.rounds == 2

    def test_lint_failure_triggers_fix(self) -> None:
        """generate → lint fail → fix → lint pass → done."""
        from services.builder_agent.pipeline import BuildPipeline

        round_count = [0]

        def lint_fn(workspace: object) -> LintResult:
            round_count[0] += 1
            return _PASS_LINT if round_count[0] > 1 else _FAIL_LINT_2

        pipeline = BuildPipeline(
            generate_fn=lambda g, n: [_file("a.py", "x")],
            test_fn=lambda ws: _PASS_TEST,
            lint_fn=lint_fn,
            fix_fn=lambda t, lint_r, f: [_file("a.py", "y")],
        )
        result = pipeline.execute("fix lint", project_name="app")
        assert result.passed is True
        assert result.rounds == 1

    def test_events_recorded_per_round(self) -> None:
        from services.builder_agent.pipeline import BuildPipeline

        call_count = [0]

        def test_fn(ws: object) -> TestResult:
            call_count[0] += 1
            return _PASS_TEST if call_count[0] > 1 else _FAIL_TEST

        pipeline = BuildPipeline(
            generate_fn=lambda g, n: [_file("a.py", "x")],
            test_fn=test_fn,
            lint_fn=lambda ws: _PASS_LINT,
            fix_fn=lambda t, lint_r, f: [_file("a.py", "y")],
        )
        result = pipeline.execute("test", project_name="t")
        stages = [e.stage for e in result.events]
        assert "generate" in stages
        assert "test" in stages
        assert "fix" in stages

    def test_no_lint_option(self) -> None:
        from services.builder_agent.pipeline import BuildPipeline

        pipeline = BuildPipeline(
            generate_fn=lambda g, n: [_file("a.py", "x")],
            test_fn=lambda ws: _PASS_TEST,
            lint_fn=lambda ws: (_ for _ in ()).throw(Exception("should not be called")),
        )
        result = pipeline.execute("skip lint", project_name="s", skip_lint=True)
        assert result.passed is True

    def test_build_result_dataclass(self) -> None:
        from services.builder_agent.pipeline import BuildResult

        r = BuildResult(
            passed=True, files=[], events=[], rounds=0,
            rounds_exceeded=False, total_duration_ms=120,
        )
        assert r.passed is True
        assert r.total_duration_ms == 120


# ═══════════════════════════════════════════════════════════════════════════════
# #2 — StagingCompositor (SHA-256 verification)
# ═══════════════════════════════════════════════════════════════════════════════


class TestStagingCompositor:
    def test_finalize_success(self) -> None:
        from services.builder_agent.staging import StagingCompositor

        content = "hello world"
        expected_hash = _sha(content)
        compositor = StagingCompositor(
            reader=lambda path: content.encode(),
            writer=lambda path, data: None,
        )
        result = compositor.finalize(
            builder_hashes={"app.py": expected_hash},
            workspace="/workspace_out",
            staging="/staging",
        )
        assert result.success is True
        assert result.files_staged == 1

    def test_finalize_hash_mismatch_rejected(self) -> None:
        from services.builder_agent.staging import HashMismatchError, StagingCompositor

        compositor = StagingCompositor(
            reader=lambda path: b"actual content",
            writer=lambda path, data: None,
        )
        with pytest.raises(HashMismatchError, match="mismatch"):
            compositor.finalize(
                builder_hashes={"app.py": "wrong_hash"},
                workspace="/workspace_out",
                staging="/staging",
            )

    def test_finalize_empty_rejected(self) -> None:
        from services.builder_agent.staging import StagingCompositor

        compositor = StagingCompositor(
            reader=lambda path: b"data",
            writer=lambda path, data: None,
        )
        with pytest.raises(ValueError, match="empty"):
            compositor.finalize(
                builder_hashes={},
                workspace="/workspace_out",
                staging="/staging",
            )

    def test_multiple_files_all_must_match(self) -> None:
        from services.builder_agent.staging import HashMismatchError, StagingCompositor

        def reader(path: str) -> bytes:
            return b"content_a" if "a.py" in path else b"content_b"

        compositor = StagingCompositor(reader=reader, writer=lambda p, d: None)
        # one hash correct, one wrong
        with pytest.raises(HashMismatchError):
            compositor.finalize(
                builder_hashes={"a.py": _sha("content_a"), "b.py": "wrong"},
                workspace="/w",
                staging="/s",
            )


# ═══════════════════════════════════════════════════════════════════════════════
# #5 — Incremental regeneration
# ═══════════════════════════════════════════════════════════════════════════════


class TestIncrementalRegeneration:
    def test_adds_new_file(self) -> None:
        from services.builder_agent.incremental import IncrementalRegenerator

        existing = [_file("app.py", "print('hello')\n")]
        new_files = [_file("settings.py", "DEBUG = True\n")]

        regen = IncrementalRegenerator(
            llm_fn=lambda existing_files, instruction: new_files
        )
        result = regen.regenerate(existing, "add a settings file")
        paths = [f.path for f in result.files]
        assert "settings.py" in paths

    def test_llm_receives_existing_context(self) -> None:
        from services.builder_agent.incremental import IncrementalRegenerator

        seen: dict[str, Any] = {}
        existing = [_file("app.py", "print('x')\n")]

        def spy_llm(files: list[GeneratedFile], instruction: str) -> list[GeneratedFile]:
            seen["file_count"] = len(files)
            seen["instruction"] = instruction
            return [_file("app.py", "print('y')\n")]

        regen = IncrementalRegenerator(llm_fn=spy_llm)
        regen.regenerate(existing, "improve error handling")
        assert seen["file_count"] == 1
        assert seen["instruction"] == "improve error handling"

    def test_modifies_existing_file(self) -> None:
        from services.builder_agent.incremental import IncrementalRegenerator

        existing = [_file("app.py", "x = 1\n")]
        updated = [_file("app.py", "x = 2\n")]

        regen = IncrementalRegenerator(llm_fn=lambda f, i: updated)
        result = regen.regenerate(existing, "change x to 2")
        assert result.files[0].content == "x = 2\n"

    def test_incremental_result_contains_diff_summary(self) -> None:
        from services.builder_agent.incremental import IncrementalResult

        r = IncrementalResult(files=(), diff_summary="Added settings.py", rounds=1)
        assert r.diff_summary == "Added settings.py"
        assert r.rounds == 1


# ═══════════════════════════════════════════════════════════════════════════════
# #7 — Rollback support
# ═══════════════════════════════════════════════════════════════════════════════


class TestRollback:
    def test_rollback_restores_previous_version(self) -> None:
        from services.builder_agent.rollback import RollbackManager

        versions: dict[str, list[str]] = {
            "tool-1": ["v1", "v2", "v3"],  # v3 is current
        }
        manager = RollbackManager(get_versions=lambda tid: versions.get(tid, []))
        result = manager.rollback("tool-1")
        assert result.previous_version == "v2"
        assert result.success is True

    def test_rollback_no_previous_fails(self) -> None:
        from services.builder_agent.rollback import RollbackError, RollbackManager

        manager = RollbackManager(get_versions=lambda tid: [])
        with pytest.raises(RollbackError, match="no previous"):
            manager.rollback("unknown")

    def test_rollback_single_version_fails(self) -> None:
        from services.builder_agent.rollback import RollbackError, RollbackManager

        manager = RollbackManager(get_versions=lambda tid: ["v1"])
        with pytest.raises(RollbackError, match="no previous"):
            manager.rollback("tool-1")

    def test_rollback_record(self) -> None:
        from services.builder_agent.rollback import RollbackResult

        r = RollbackResult(
            tool_id="tool-1",
            previous_version="v2",
            success=True,
        )
        assert r.previous_version == "v2"
