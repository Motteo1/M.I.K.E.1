"""Self-Diagnostic Agent domain logic (P2-T20, ARCHITECTURE.md §2.12, §3.16).

Responsibilities (all side-effecting binaries/LLMs injected as callables so
the logic is unit-testable and air-gap safe):

1. **Scanner harness** — runs ``pylint`` / ``bandit`` against the monorepo
   via an injected ``run_fn`` (the builder_agent runner convention) and
   parses their outputs into ``Finding`` records.  ``scan()`` dispatches by
   name; trivy (offline DB, §2.12) plugs in the same way in production.

2. **Diagnostic runs** — one ``diagnostic_run`` row per scan cycle
   (§2.12): trigger ∈ {scheduled, manual, alert}, services scanned,
   scanners run, finding counts, and overall status
   (running/pass/warn/fail).

3. **Patch proposals** — ``diff_fn`` is the LLM seam (production wires an
   Ollama qwen2.5-coder call that returns a unified diff).  Proposals are
   validated (unified-diff shape, non-empty, known patch_type) and stored
   as ``system_patch`` rows with ``apply_status=proposed``.

4. **Patch approval pipeline** — §4.3 non-negotiable floor:
   ``system_patch`` (any) → Tier 3.  ``apply_patch`` refuses anything not
   approved at tier ≥ ``PATCH_MIN_TIER``.

5. **Integration health harness** — injected ``runner`` probes internal
   endpoints; results aggregate into a pass/fail summary for the run.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session  # noqa: TC002 - runtime ORM writes

from mike_common.db.models.diagnostics import DiagnosticRun, SystemPatch

__all__ = [
    "PATCH_MIN_TIER",
    "DiagnosticAgent",
    "Finding",
    "FindingError",
    "IntegrationProbe",
    "PatchProposal",
    "PatchValidationError",
    "RunRecord",
    "ScannerNotFoundError",
]

RunFn = Callable[..., Any]

#: §4.3 floor rule — system_patch (any) requires Tier 3 (MFA + cooldown).
PATCH_MIN_TIER = 3

VALID_TRIGGERS = frozenset({"scheduled", "manual", "alert"})
VALID_PATCH_TYPES = frozenset({"bugfix", "security", "perf", "refactor"})
VALID_SCANNERS = frozenset({"pylint", "bandit", "trivy", "integration"})

_SEVERITY_ORDER = {"low": 1, "medium": 2, "high": 3, "critical": 4, "error": 4}

_PYLINT_RE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+):\s*\[(?P<code>[A-Z]\d+)\((?P<symbol>[a-z0-9-]+)\)[^\]]*\]\s*(?P<msg>.*)$"
)
_PYLINT_SEVERITY = {"E": "error", "F": "error", "R": "warning", "W": "low", "C": "low", "I": "low"}
_BANDIT_SEVERITY = {"LOW": "low", "MEDIUM": "medium", "HIGH": "high"}


class FindingError(ValueError):
    """Scanner output could not be parsed."""


class ScannerNotFoundError(RuntimeError):
    """The scanner binary is missing or timed out (environment problem)."""


class PatchValidationError(ValueError):
    """A patch proposal violates §2.12 constraints."""


# ── Findings ─────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class Finding:
    """One scanner finding, normalised across pylint/bandit/trivy."""

    detected_by: str
    file: str
    line: int
    severity: str  # low/medium/high/critical/error
    title: str
    message: str
    rule: str | None = None

    @classmethod
    def from_pylint(cls, output: str) -> list[Finding]:
        findings: list[Finding] = []
        for line in output.splitlines():
            match = _PYLINT_RE.match(line.strip())
            if not match:
                continue
            code = match.group("code")
            severity = _PYLINT_SEVERITY.get(code[0], "low")
            findings.append(
                cls(
                    detected_by="pylint",
                    file=match.group("file"),
                    line=int(match.group("line")),
                    severity=severity,
                    title=match.group("symbol"),
                    message=match.group("msg"),
                    rule=code,
                )
            )
        return findings

    @classmethod
    def from_bandit(cls, output: str) -> list[Finding]:
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise FindingError(f"bandit output is not valid JSON: {exc}") from exc
        results = payload.get("results", [])
        findings: list[Finding] = []
        for item in results:
            findings.append(
                cls(
                    detected_by="bandit",
                    file=str(item.get("filename", "")),
                    line=int(item.get("line_number", 0) or 0),
                    severity=_BANDIT_SEVERITY.get(
                        str(item.get("issue_severity", "LOW")).upper(), "low"
                    ),
                    title=str(item.get("test_name", "bandit")),
                    message=str(item.get("issue_text", "")),
                    rule=str(item.get("test_id", "")),
                )
            )
        return findings


# ── Scanner harness ──────────────────────────────────────────────────────────


def _run_or_raise(run_fn: RunFn, cmd: tuple[str, ...]) -> str:
    try:
        proc = run_fn(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError as exc:
        raise ScannerNotFoundError(f"scanner binary missing: {cmd[0]}") from exc
    except TimeoutError as exc:
        raise ScannerNotFoundError(f"scanner timed out: {cmd[0]}") from exc
    return str(getattr(proc, "stdout", ""))


class DiagnosticAgent:
    """Runs scanner harnesses and manages the §2.12 lifecycle."""

    def __init__(
        self,
        *,
        run_fn: RunFn | None = None,
        bandit_output: str | None = None,
    ) -> None:
        self._run_fn = run_fn
        self._bandit_output = bandit_output
        self.last_findings: list[Finding] = []

    # ── Scanners ─────────────────────────────────────────────────────────

    def scan_pylint(self, targets: Sequence[str], *, report_dir: str | None = None) -> list[Finding]:
        if self._run_fn is None:
            raise ScannerNotFoundError("no run_fn configured")
        cmd = ("pylint", "--output-format=parseable", *targets)
        output = _run_or_raise(self._run_fn, cmd)
        _ = report_dir
        return Finding.from_pylint(output)

    def scan_bandit(self, targets: Sequence[str]) -> list[Finding]:
        if self._bandit_output is not None:
            return Finding.from_bandit(self._bandit_output)
        if self._run_fn is None:
            raise ScannerNotFoundError("no run_fn configured")
        cmd = ("bandit", "-f", "json", "-q", *targets)
        return Finding.from_bandit(_run_or_raise(self._run_fn, cmd))

    def scan(self, scanner: str, targets: Sequence[str]) -> list[Finding]:
        if scanner == "pylint":
            return self.scan_pylint(targets)
        if scanner == "bandit":
            return self.scan_bandit(targets)
        raise ValueError(f"unknown scanner {scanner!r}; supported: pylint, bandit")

    # ── Diagnostic run lifecycle ──────────────────────────────────────────

    def run(
        self,
        session: Session,
        *,
        trigger: str,
        services: Sequence[str],
        scanners: Sequence[str],
    ) -> RunRecord:
        if trigger not in VALID_TRIGGERS:
            raise ValueError(f"trigger must be one of {sorted(VALID_TRIGGERS)}")

        findings: list[Finding] = []
        for scanner in scanners:
            findings.extend(self.scan(scanner, list(services)))
        self.last_findings = findings

        critical = sum(1 for f in findings if f.severity in {"critical", "error", "high"})
        status = "fail" if critical else ("warn" if findings else "pass")

        row = DiagnosticRun(
            id=uuid.uuid4(),
            trigger=trigger,
            services_scanned=list(services),
            scanners_run=list(scanners),
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
            total_findings=len(findings),
            critical_findings=critical,
            overall_status=status,
        )
        session.add(row)
        session.flush()
        return RunRecord(
            id=row.id,
            trigger=row.trigger,
            services_scanned=list(row.services_scanned),
            scanners_run=list(row.scanners_run),
            started_at=row.started_at,
            completed_at=row.completed_at,
            total_findings=row.total_findings,
            critical_findings=row.critical_findings,
            overall_status=row.overall_status,
        )

    # ── Patch proposal + approval ─────────────────────────────────────────

    def propose_patch(
        self,
        session: Session,
        *,
        findings: Sequence[Finding],
        diff_text: str,
        target_service: str,
        git_repo: str,
        run_id: uuid.UUID | None = None,
        patch_type: str = "bugfix",
        diff_fn: Callable[[str, Sequence[Finding]], str] | None = None,
    ) -> PatchProposal:
        proposal = PatchProposal.from_findings(
            findings=list(findings),
            diff_text=diff_text,
            target_service=target_service,
            git_repo=git_repo,
            patch_type=patch_type,
            diff_fn=diff_fn,
        )
        row = SystemPatch(
            id=proposal.patch_id,
            target_service=proposal.target_service,
            git_repo=proposal.git_repo,
            branch="main",
            patch_type=proposal.patch_type,
            severity=proposal.severity,
            detected_by=proposal.detected_by,
            findings_json={"run_id": str(run_id) if run_id else None, "findings": [
                {"file": f.file, "line": f.line, "rule": f.rule, "severity": f.severity}
                for f in findings
            ]},
            diff_text=proposal.diff_text,
            apply_status="proposed",
        )
        session.add(row)
        session.flush()
        return proposal

    def apply_patch(
        self,
        session: Session,
        *,
        patch_id: uuid.UUID,
        approval_tier: int,
        approval_status: str,
    ) -> PatchProposal:
        if approval_tier < PATCH_MIN_TIER or approval_status != "approved":
            raise PatchValidationError(
                f"applying a system patch requires an approved Tier {PATCH_MIN_TIER} request"
            )
        row = session.get(SystemPatch, patch_id)
        if row is None:
            raise PatchValidationError(f"patch {patch_id} not found")
        row.apply_status = "applied"
        row.applied_at = datetime.now(UTC)
        session.flush()
        return PatchProposal(
            patch_id=row.id,
            target_service=row.target_service,
            git_repo=row.git_repo,
            patch_type=row.patch_type,
            severity=row.severity,
            detected_by=row.detected_by,
            diff_text=row.diff_text,
            apply_status=row.apply_status,
        )


@dataclass(slots=True)
class RunRecord:
    """In-memory mirror of the §2.12 ``diagnostic_run`` table."""

    id: uuid.UUID
    trigger: str
    services_scanned: list[str]
    scanners_run: list[str]
    started_at: datetime | None
    completed_at: datetime | None
    total_findings: int
    critical_findings: int
    overall_status: str
    report_artifact_path: str | None = None
    findings: list[Finding] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PatchProposal:
    """A proposed fix, mirroring the §2.12 ``system_patch`` row."""

    patch_id: uuid.UUID
    target_service: str
    git_repo: str
    patch_type: str
    severity: str
    detected_by: str
    diff_text: str
    apply_status: str = "proposed"
    branch: str = "main"

    @classmethod
    def from_findings(
        cls,
        *,
        findings: Sequence[Finding],
        diff_text: str,
        target_service: str,
        git_repo: str,
        patch_type: str,
        diff_fn: Callable[[str, Sequence[Finding]], str] | None = None,
    ) -> PatchProposal:
        if not findings:
            raise PatchValidationError("cannot propose a patch without findings")
        if patch_type not in VALID_PATCH_TYPES:
            raise PatchValidationError(
                f"patch_type must be one of {sorted(VALID_PATCH_TYPES)}"
            )
        if diff_fn is not None:
            diff_text = diff_fn(diff_text, findings)
        if not diff_text or not diff_text.strip():
            raise PatchValidationError("proposed patch has empty diff")
        if not diff_text.startswith("--- ") or "+++" not in diff_text or "@@" not in diff_text:
            raise PatchValidationError("proposed patch is not a unified diff")
        severity = _max_severity(findings)
        return cls(
            patch_id=uuid.uuid4(),
            target_service=target_service,
            git_repo=git_repo,
            patch_type=patch_type,
            severity=severity,
            detected_by=findings[0].detected_by,
            diff_text=diff_text,
        )


def _max_severity(findings: Sequence[Finding]) -> str:
    rank = max(_SEVERITY_ORDER.get(f.severity, 0) for f in findings)
    return next(name for name, value in _SEVERITY_ORDER.items() if value == rank)


# ── Integration health harness ───────────────────────────────────────────────

ProbeRunner = Callable[[str, float], tuple[bool, str]]


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    url: str
    healthy: bool
    detail: str


@dataclass(frozen=True, slots=True)
class HealthSummary:
    total: int
    failed: int

    @property
    def healthy(self) -> bool:
        return self.failed == 0


class IntegrationProbe:
    """Probes internal service endpoints; runner injected for tests."""

    def __init__(
        self,
        *,
        runner: ProbeRunner,
        results: dict[str, tuple[bool, str]] | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self._runner = runner
        self._results = results if results is not None else {}
        self._timeout_s = timeout_s

    def check(self, url: str) -> ProbeOutcome:
        try:
            healthy, detail = self._runner(url, self._timeout_s)
        except TimeoutError as exc:
            healthy, detail = False, str(exc)
        except Exception as exc:
            healthy, detail = False, str(exc)
        self._results[url] = (healthy, detail)
        return ProbeOutcome(url=url, healthy=healthy, detail=detail)

    def run_suite(self, urls: Sequence[str]) -> HealthSummary:
        outcomes = [self.check(url) for url in urls]
        failed = sum(1 for o in outcomes if not o.healthy)
        return HealthSummary(total=len(outcomes), failed=failed)

    @staticmethod
    def default_targets() -> tuple[str, ...]:
        return (
            "http://api-gateway:8000/health",
            "http://postgres:5432",
            "http://ollama:11434/api/tags",
            "http://chroma:8000/api/v1/heartbeat",
            "http://knowledge-bank:8100/health",
        )
