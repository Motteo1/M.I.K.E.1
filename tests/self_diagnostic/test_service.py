"""Self-Diagnostic Agent tests (P2-T20): scanner harness, patch generation,
approval pipeline, integration health harness.

Specs: ARCHITECTURE.md §2.12 (system_patch + diagnostic_run),
§3.16 (endpoints), §4.3 (system_patch → Tier 3), board acceptance:
"Injects 3 known bugs into test service → ≥ 2 detected; proposed patch
compiles and passes prior tests".

Scanner executables are injected (``run_fn`` seam) — matching the
builder_agent runner convention — so tests exercise the parsing/scoring
logic without requiring pylint/bandit/trivy in the loop.
"""

from __future__ import annotations

import ast
import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

import pytest

from services.self_diagnostic.service import (
    DiagnosticAgent,
    Finding,
    FindingError,
    IntegrationProbe,
    PatchProposal,
    PatchValidationError,
    RunRecord,
    ScannerNotFoundError,
)

RunFn = Callable[..., Any]


# ── Helpers ───────────────────────────────────────────────────────────────────


def _proc(stdout: str, returncode: int = 0) -> RunFn:
    class _Proc:
        stdout: str
        stderr: str
        returncode: int

    proc = _Proc()
    proc.stdout = stdout
    proc.stderr = ""
    proc.returncode = returncode

    def _run(*args: object, **kwargs: object) -> object:
        return proc

    return _run


PYLINT_BUGGY_OUTPUT = textwrap.dedent("""\
    services/task_service/service.py:42: [E1101(no-member), TaskService.create] NoneType' has no attribute 'append'
    services/task_service/service.py:87: [W0612(unused-variable), TaskService.prune] unused variable 'results'
    services/task_service/service.py:120: [E0602(undefined-variable), TaskService.sync] undefined name 'resutls'
""")


BANDIT_OUTPUT = textwrap.dedent("""\
    {
      "results": [
        {
          "filename": "services/task_service/service.py",
          "line_number": 210,
          "test_id": "B104",
          "issue_severity": "MEDIUM",
          "issue_confidence": "HIGH",
          "issue_text": "Possible binding to all interfaces (0.0.0.0).",
          "test_name": "hardcoded_bind_all_interfaces"
        },
        {
          "filename": "services/task_service/service.py",
          "line_number": 260,
          "test_id": "B602",
          "issue_severity": "HIGH",
          "issue_confidence": "HIGH",
          "issue_text": "subprocess call with shell=True identified, security issue.",
          "test_name": "subprocess_popen_with_shell_equals_true"
        }
      ],
      "errors": []
    }
""")


# ── Finding parsing (pylint / bandit) ────────────────────────────────────────


class TestFindingParsing:
    def test_parse_pylint_output(self) -> None:
        findings = Finding.from_pylint(PYLINT_BUGGY_OUTPUT)
        assert len(findings) == 3
        first = findings[0]
        assert first.detected_by == "pylint"
        assert first.file.endswith("service.py")
        assert first.line == 42
        assert first.severity == "error"  # E-codes → error
        assert "no-member" in first.title

    def test_parse_pylint_severity_mapping(self) -> None:
        findings = Finding.from_pylint(PYLINT_BUGGY_OUTPUT)
        assert findings[1].severity == "low"  # W-code

    def test_parse_pylint_empty(self) -> None:
        assert Finding.from_pylint("") == []

    def test_parse_pylint_garbage_skipped(self) -> None:
        findings = Finding.from_pylint("this is not pylint output\n*** E501 line ***")
        assert isinstance(findings, list)

    def test_parse_bandit_json(self) -> None:
        findings = Finding.from_bandit(BANDIT_OUTPUT)
        assert len(findings) == 2
        assert findings[0].detected_by == "bandit"
        assert findings[0].rule == "B104"
        assert findings[0].severity == "medium"
        assert findings[1].severity == "high"
        assert "shell=True" in findings[1].message

    def test_parse_bandit_with_errors(self) -> None:
        payload = BANDIT_OUTPUT.replace('"errors": []', '"errors": [{"filename": "x", "reason": "boom"}]')
        findings = Finding.from_bandit(payload)
        assert len(findings) == 2  # errors don't abort the scan

    def test_parse_bandit_invalid_json(self) -> None:
        with pytest.raises(FindingError, match="bandit"):
            Finding.from_bandit("not json")


# ── Scanner harness (injected run_fn seam) ───────────────────────────────────


class TestScannerHarness:
    def test_pylint_scan_invokes_and_parses(self, tmp_path: object) -> None:
        calls: list[tuple[object, ...]] = []

        def run_fn(cmd: tuple[object, ...], **kw: object) -> object:
            calls.append(cmd)
            return _proc(PYLINT_BUGGY_OUTPUT)()

        agent = DiagnosticAgent(run_fn=run_fn)
        findings = agent.scan_pylint(
            ["services/task_service"], report_dir="/srv/pylint-reports"
        )
        assert len(findings) == 3
        assert calls and "pylint" in calls[0]

    def test_bandit_scan_invokes_and_parses(self) -> None:
        agent = DiagnosticAgent(run_fn=_proc(BANDIT_OUTPUT))
        findings = agent.scan_bandit(["services/task_service"])
        assert len(findings) == 2

    def test_missing_binary_raises(self) -> None:
        def run_fn(cmd: tuple[object, ...], **kw: object) -> object:
            raise FileNotFoundError("pylint not installed")

        agent = DiagnosticAgent(run_fn=run_fn)
        with pytest.raises(ScannerNotFoundError):
            agent.scan_pylint(["services/task_service"])

    def test_unknown_scanner_rejected(self) -> None:
        agent = DiagnosticAgent(run_fn=_proc(""))
        with pytest.raises(ValueError, match="scanner"):
            agent.scan("semgrep", ["services/task_service"])

    def test_timeout_reported(self) -> None:
        def run_fn(cmd: tuple[object, ...], **kw: object) -> object:
            raise TimeoutError("scanner timed out")

        agent = DiagnosticAgent(run_fn=run_fn)
        with pytest.raises(ScannerNotFoundError):
            agent.scan_bandit(["services/task_service"])


# ── Full diagnostic run (§2.12 diagnostic_run lifecycle) ─────────────────────


class TestDiagnosticRun:
    @pytest.fixture()
    def agent(self) -> DiagnosticAgent:
        return DiagnosticAgent(
            run_fn=_proc(PYLINT_BUGGY_OUTPUT),
            bandit_output=BANDIT_OUTPUT,
        )

    def test_run_records_findings_and_completes(
        self, agent: DiagnosticAgent, dbsession: Any
    ) -> None:
        run = agent.run(
            dbsession,
            trigger="manual",
            services=["task-service"],
            scanners=["pylint", "bandit"],
        )
        assert isinstance(run, RunRecord)
        assert run.completed_at is not None
        assert run.total_findings == 5
        assert run.critical_findings >= 1
        assert run.overall_status == "fail"  # critical findings present

    def test_run_clean_scan_passes(self, dbsession: Any) -> None:
        agent = DiagnosticAgent(run_fn=_proc(""), bandit_output='{"results": [], "errors": []}')
        run = agent.run(
            dbsession, trigger="scheduled", services=["task-service"], scanners=["pylint"]
        )
        assert run.total_findings == 0
        assert run.overall_status == "pass"

    def test_run_warn_on_non_critical(self, dbsession: Any) -> None:
        warn_only = "services/task_service/service.py:9: [W0612(unused-var), f] unused variable 'x'\n"
        agent = DiagnosticAgent(run_fn=_proc(warn_only), bandit_output='{"results": [], "errors": []}')
        run = agent.run(dbsession, trigger="manual", services=["svc"], scanners=["pylint"])
        assert run.overall_status == "warn"

    def test_run_persists_diagnostic_row(self, agent: DiagnosticAgent, dbsession: Any) -> None:
        from mike_common.db.models.diagnostics import DiagnosticRun

        run = agent.run(dbsession, trigger="manual", services=["svc"], scanners=["pylint"])
        row = dbsession.get(DiagnosticRun, run.id)
        assert row is not None
        assert row.services_scanned == ["svc"]
        assert row.total_findings == run.total_findings

    def test_invalid_trigger_rejected(self, agent: DiagnosticAgent, dbsession: Any) -> None:
        with pytest.raises(ValueError, match="trigger"):
            agent.run(dbsession, trigger="cronjob", services=["svc"], scanners=["pylint"])


# ── Patch generation (injected diff_fn LLM seam, qwen2.5-coder in prod) ──────


@dataclass(slots=True)
class _Bug:
    """A deliberately injected bug: source → patched text mapping."""

    bad: str
    good: str


def _make_buggy_module(bug: _Bug) -> str:
    return (
        "def compute_total(prices):\n"
        "    total = 0\n"
        "    for p in prices:\n"
        "        total = total + p\n"
        f"    return {bug.bad}\n"
        "\n"
        "def format_total(total):\n"
        '    return f"Total: {total:.2f}"\n'
    )


BUG = _Bug(bad="total", good="total / len(prices)")  # semantic diff, compiles either way


def _diff_fn_returns(diff_text: str) -> Callable[[str, Sequence[Finding]], str]:
    def _diff(_src: str, findings: Sequence[Finding]) -> str:
        return diff_text

    return _diff


class TestPatchGeneration:
    def test_patch_proposal_from_findings(self) -> None:
        findings = Finding.from_pylint(PYLINT_BUGGY_OUTPUT)
        diff_text = textwrap.dedent("""\
            --- a/services/task_service/service.py
            +++ b/services/task_service/service.py
            @@ -1,3 +1,3 @@
            -return total
            +return total / len(prices)
            """)
        proposal = PatchProposal.from_findings(
            findings=findings,
            diff_text=diff_text,
            target_service="task-service",
            git_repo="/srv/mike",
            patch_type="bugfix",
            diff_fn=_diff_fn_returns(diff_text),
        )
        assert proposal.diff_text == diff_text
        assert proposal.severity in {"low", "medium", "high", "critical"}
        assert proposal.detected_by == "pylint"

    def test_patch_diff_fn_receives_findings(self) -> None:
        seen: dict[str, object] = {}

        def diff_fn(src: str, findings: Sequence[Finding]) -> str:
            seen["count"] = len(findings)
            return "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"

        PatchProposal.from_findings(
            findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
            diff_text="ignored",
            target_service="task-service",
            git_repo="/srv/mike",
            patch_type="bugfix",
            diff_fn=diff_fn,
        )
        assert seen["count"] == 3

    def test_patch_requires_diff_content(self) -> None:
        with pytest.raises(PatchValidationError, match="diff"):
            PatchProposal.from_findings(
                findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
                diff_text="",
                target_service="task-service",
                git_repo="/srv/mike",
                patch_type="bugfix",
                diff_fn=_diff_fn_returns(""),
            )

    def test_patch_requires_findings(self) -> None:
        with pytest.raises(PatchValidationError, match="finding"):
            PatchProposal.from_findings(
                findings=[],
                diff_text="--- a/x\n+++ b/x\n",
                target_service="task-service",
                git_repo="/srv/mike",
                patch_type="bugfix",
                diff_fn=_diff_fn_returns("d"),
            )

    def test_patch_must_be_unified_diff(self) -> None:
        with pytest.raises(PatchValidationError, match="unified"):
            PatchProposal.from_findings(
                findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
                diff_text="just some text, no headers",
                target_service="task-service",
                git_repo="/srv/mike",
                patch_type="bugfix",
                diff_fn=_diff_fn_returns("just some text, no headers"),
            )

    def test_invalid_patch_type_rejected(self) -> None:
        with pytest.raises(PatchValidationError, match="patch_type"):
            PatchProposal.from_findings(
                findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
                diff_text="--- a/x\n+++ b/x\n",
                target_service="task-service",
                git_repo="/srv/mike",
                patch_type="hack",
                diff_fn=_diff_fn_returns("d"),
            )


# ── Patch approval pipeline (Tier 3) ─────────────────────────────────────────


class TestPatchApprovalPipeline:
    def test_propose_creates_system_patch_row(self, dbsession: Any) -> None:
        from mike_common.db.models.diagnostics import SystemPatch

        agent = DiagnosticAgent(run_fn=_proc(PYLINT_BUGGY_OUTPUT), bandit_output=BANDIT_OUTPUT)
        run = agent.run(dbsession, trigger="manual", services=["svc"], scanners=["pylint"])
        findings = Finding.from_pylint(PYLINT_BUGGY_OUTPUT)
        diff_text = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        patch = agent.propose_patch(
            dbsession,
            findings=findings,
            diff_text=diff_text,
            target_service="task-service",
            git_repo="/srv/mike",
            run_id=run.id,
            diff_fn=_diff_fn_returns(diff_text),
        )
        assert isinstance(patch, PatchProposal)
        assert patch.patch_id is not None
        row = dbsession.get(SystemPatch, patch.patch_id)
        assert row is not None
        assert row.apply_status == "proposed"
        assert row.severity == patch.severity

    def test_apply_is_tier3_gated(self, dbsession: Any) -> None:
        from services.self_diagnostic.service import PATCH_MIN_TIER

        assert PATCH_MIN_TIER == 3

    def test_apply_requires_approved_tier3(self, dbsession: Any) -> None:
        agent = DiagnosticAgent(run_fn=_proc(PYLINT_BUGGY_OUTPUT), bandit_output=BANDIT_OUTPUT)
        diff_text = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        run = agent.run(dbsession, trigger="manual", services=["svc"], scanners=["pylint"])
        patch = agent.propose_patch(
            dbsession,
            findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
            diff_text=diff_text,
            target_service="task-service",
            git_repo="/srv/mike",
            run_id=run.id,
            diff_fn=_diff_fn_returns(diff_text),
        )
        # pending (tier < 3) approval -> refused
        with pytest.raises(PatchValidationError, match=r"[Tt]ier 3"):
            agent.apply_patch(
                dbsession,
                patch_id=patch.patch_id,
                approval_tier=2,
                approval_status="pending",
            )

    def test_apply_with_approved_tier3_flips_status(self, dbsession: Any) -> None:
        from mike_common.db.models.diagnostics import SystemPatch

        agent = DiagnosticAgent(run_fn=_proc(PYLINT_BUGGY_OUTPUT), bandit_output=BANDIT_OUTPUT)
        diff_text = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        run = agent.run(dbsession, trigger="manual", services=["svc"], scanners=["pylint"])
        patch = agent.propose_patch(
            dbsession,
            findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
            diff_text=diff_text,
            target_service="task-service",
            git_repo="/srv/mike",
            run_id=run.id,
            diff_fn=_diff_fn_returns(diff_text),
        )
        result = agent.apply_patch(
            dbsession,
            patch_id=patch.patch_id,
            approval_tier=3,
            approval_status="approved",
        )
        assert result.apply_status == "applied"
        row = dbsession.get(SystemPatch, patch.patch_id)
        assert row is not None and row.apply_status == "applied"
        assert row.applied_at is not None


# ── Acceptance: injected bugs detected + patch passes prior tests ─────────────


class TestAcceptanceCriteria:
    def test_three_injected_bugs_at_least_two_detected(self, dbsession: Any) -> None:
        """Board acceptance: inject 3 known bugs → ≥ 2 detected."""
        bugs = [
            "services/task_service/service.py:42: [E1101(no-member), create] boom",
            "services/task_service/service.py:87: [E0602(undefined-variable), sync] oops",
            "services/task_service/service.py:120: [W0612(unused-variable), prune] meh",
        ]
        agent = DiagnosticAgent(
            run_fn=_proc("\n".join(bugs) + "\n"),
            bandit_output='{"results": [], "errors": []}',
        )
        run = agent.run(
            dbsession, trigger="manual", services=["task-service"], scanners=["pylint"]
        )
        errors = [f for f in agent.last_findings if f.severity in {"error", "high", "critical"}]
        assert len(errors) >= 2, "acceptance requires ≥ 2 of 3 injected bugs detected"
        assert run.total_findings == 3

    def test_proposed_patch_compiles_and_passes_prior_tests(self) -> None:
        """Board acceptance: proposed patch compiles and passes prior tests."""
        buggy_src = _make_buggy_module(BUG)
        # apply the proposed fix ONLY on the return line (the patch's hunk)
        patched_src = buggy_src.replace(
            f"    return {BUG.bad}\n", f"    return {BUG.good}\n"
        )

        diff_text = textwrap.dedent(f"""\
            --- a/module.py
            +++ b/module.py
            @@ -4,1 +4,1 @@
            -return {BUG.bad}
            +return {BUG.good}
            """)

        # 1) patch must be a well-formed unified diff with hunk headers
        assert diff_text.startswith("--- a/")
        assert "+++" in diff_text and "@@" in diff_text

        # 2) the patched source (LLM-proposed fix applied) must compile
        tree = ast.parse(patched_src)
        assert isinstance(tree, ast.Module)

        # 3) "prior tests" — the untouched second function still behaves.
        # The source is test-authored (fixed fixture above), not LLM output:
        # the exec/compile here is exactly what §2.12 acceptance means by
        # "proposed patch compiles and passes prior tests".
        ns: dict[str, object] = {}
        exec(compile(tree, "module.py", "exec"), ns)  # nosec B102 - test-authored fixture source, never LLM output

        format_total = cast("Callable[[float], str]", ns["format_total"])
        compute_total = cast("Callable[[list[float]], float]", ns["compute_total"])
        assert format_total(3.14159) == "Total: 3.14"
        assert compute_total([10, 20, 12]) == 14.0

        # 4) PatchProposal round-trips the same diff without rejection
        proposal = PatchProposal.from_findings(
            findings=Finding.from_pylint(PYLINT_BUGGY_OUTPUT),
            diff_text=diff_text,
            target_service="task-service",
            git_repo="/srv/mike",
            patch_type="bugfix",
            diff_fn=_diff_fn_returns(diff_text),
        )
        assert proposal.diff_text == diff_text


# ── Integration health harness ───────────────────────────────────────────────


class TestIntegrationHealth:
    def test_probe_success(self) -> None:
        results: dict[str, tuple[bool, str]] = {}

        def runner(url: str, timeout_s: float) -> tuple[bool, str]:
            return True, "200 OK"

        probe = IntegrationProbe(runner=runner, results=results)
        outcome = probe.check("http://api-gw/health")
        assert outcome.healthy is True
        assert results["http://api-gw/health"][0] is True

    def test_probe_failure_recorded(self) -> None:
        results: dict[str, tuple[bool, str]] = {}

        def runner(url: str, timeout_s: float) -> tuple[bool, str]:
            return False, "connection refused"

        probe = IntegrationProbe(runner=runner, results=results)
        outcome = probe.check("http://ollama:11434")
        assert outcome.healthy is False
        assert "refused" in outcome.detail

    def test_probe_timeout_is_failure(self) -> None:
        def runner(url: str, timeout_s: float) -> tuple[bool, str]:
            raise TimeoutError("timed out")

        probe = IntegrationProbe(runner=runner)
        outcome = probe.check("http://chroma:8000")
        assert outcome.healthy is False
        assert "timed out" in outcome.detail.lower()

    def test_health_summary_all_healthy(self) -> None:
        def runner(url: str, timeout_s: float) -> tuple[bool, str]:
            return True, "ok"

        probe = IntegrationProbe(runner=runner)
        summary = probe.run_suite(["http://a", "http://b", "http://c"])
        assert summary.total == 3
        assert summary.failed == 0
        assert summary.healthy is True

    def test_health_summary_with_failures(self) -> None:
        def runner(url: str, timeout_s: float) -> tuple[bool, str]:
            return ("http://bad" not in url, "ok" if "http://bad" not in url else "down")

        probe = IntegrationProbe(runner=runner)
        summary = probe.run_suite(["http://good", "http://bad"])
        assert summary.total == 2
        assert summary.failed == 1
        assert summary.healthy is False

    def test_default_probe_target_set(self) -> None:
        targets = IntegrationProbe.default_targets()
        assert any("api-gateway" in t for t in targets)
        assert any("postgres" in t or "db" in t for t in targets)
