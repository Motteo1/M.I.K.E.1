"""Code Review Service (P2-T17, ARCHITECTURE.md §2.15, §3.13, Enhancement 8).

Pipeline: pygit2 diff (base commit vs parent/branch) → injected LLM
``findings_fn`` (severity/file/line/title/recommendation/code_snippet) →
deterministic 0-100 overall score → §2.12 ``system_patch`` proposal
(apply is Tier 3 per §4.3 floor: system_patch → 3, MFA + cooldown).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pygit2

__all__ = [
    "CodeReviewError",
    "CodeReviewService",
    "DiffFile",
    "Finding",
    "RepositoryDiff",
    "ReviewRecord",
    "SystemPatchProposal",
]

VALID_SEVERITIES = frozenset({"low", "medium", "high", "critical"})

# §2.15 findings JSONB shape: {severity, file, line, title, recommendation, code_snippet}
SEVERITY_WEIGHTS: dict[str, int] = {
    "low": 2,
    "medium": 6,
    "high": 15,
    "critical": 40,
}

# §4.3 non-negotiable floor: system_patch (any) → Tier 3
SYSTEM_PATCH_MIN_TIER = 3


class CodeReviewError(RuntimeError):
    """Review could not be completed (repo, diff, LLM, or payload issue)."""


@dataclass(frozen=True, slots=True)
class DiffFile:
    """One changed file in a repository diff."""

    path: str
    change: str  # added/modified/deleted/renamed
    additions: int
    deletions: int
    patch: str  # unified diff text for this file


@dataclass(frozen=True, slots=True)
class RepositoryDiff:
    commit_hash: str
    diff_against: str | None
    files: list[DiffFile] = field(default_factory=list)

    @property
    def diff_text(self) -> str:
        return "\n".join(f.patch for f in self.files)


@dataclass(frozen=True, slots=True)
class Finding:
    """One LLM review finding (§2.15 findings JSONB entry)."""

    severity: str
    file: str
    line: int
    title: str
    recommendation: str
    code_snippet: str = ""

    def __post_init__(self) -> None:
        if self.severity not in VALID_SEVERITIES:
            raise CodeReviewError(
                f"severity must be one of {sorted(VALID_SEVERITIES)}, got {self.severity!r}"
            )


@dataclass(frozen=True, slots=True)
class ReviewRecord:
    """Mirror of the §2.15 ``code_review`` table."""

    id: uuid.UUID
    user_id: uuid.UUID
    tool_id: uuid.UUID
    git_repo: str
    commit_hash: str
    diff_against: str | None
    reviewer: str
    findings: list[Finding]
    summary: str
    overall_score: int
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    suggested_patch_id: uuid.UUID | None = None
    approval_id: uuid.UUID | None = None

    def severity_distribution(self) -> dict[str, int]:
        dist = {sev: 0 for sev in ("critical", "high", "medium", "low")}
        for f in self.findings:
            dist[f.severity] += 1
        return dist


@dataclass(frozen=True, slots=True)
class SystemPatchProposal:
    """Mirror of the §2.12 ``system_patch`` table (proposed state)."""

    id: uuid.UUID
    target_service: str
    git_repo: str
    branch: str
    patch_type: str  # bugfix/security/perf/refactor
    severity: str
    detected_by: str
    findings_json: list[dict[str, str | int]]
    diff_text: str
    apply_status: str  # proposed/applying/applied/failed/reverted
    min_approval_tier: int
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


FindingsFn = Callable[[str, list[DiffFile]], tuple[list[Finding], str]]


def _score(findings: list[Finding]) -> int:
    """Deterministic 0-100: 100 minus summed severity weights, clamped."""
    penalty = sum(SEVERITY_WEIGHTS[f.severity] for f in findings)
    return max(0, min(100, 100 - penalty))


def _change_of(delta: pygit2.DiffDelta) -> str:
    flags = delta.status
    if flags == pygit2.GIT_DELTA_ADDED:
        return "added"
    if flags == pygit2.GIT_DELTA_DELETED:
        return "deleted"
    if flags == pygit2.GIT_DELTA_RENAMED:
        return "renamed"
    return "modified"


class CodeReviewService:
    """Diff extraction + LLM findings + scoring + patch proposals."""

    def __init__(
        self,
        *,
        findings_fn: FindingsFn,
        reviewer: str = "mike",
    ) -> None:
        self._findings_fn = findings_fn
        self._reviewer = reviewer
        self._reviews: dict[uuid.UUID, ReviewRecord] = {}

    # ── diff extraction (real pygit2) ────────────────────────────────

    def diff_repository(
        self,
        *,
        git_repo: str,
        commit_hash: str,
        diff_against: str | None = None,
    ) -> RepositoryDiff:
        repo_path = Path(git_repo)
        if not repo_path.exists():
            raise CodeReviewError(f"repository not found: {git_repo}")
        try:
            repo = pygit2.Repository(str(repo_path))
            commit_obj = repo.get(commit_hash)
            if commit_obj is None or not isinstance(commit_obj, pygit2.Commit):
                raise CodeReviewError(f"unknown commit: {commit_hash}")
            if diff_against is not None:
                base_obj = repo.revparse_single(diff_against)
            elif commit_obj.parents:
                base_obj = commit_obj.parents[0]
            else:
                base_obj = None
            if base_obj is None:
                raise CodeReviewError("commit has no parent to diff against")
            diff = repo.diff(base_obj, commit_obj, context_lines=3)
            files: list[DiffFile] = []
            for p in diff:
                delta = p.delta
                # Prefer the new path; deletions only have the old path.
                path = delta.new_file.path or delta.old_file.path
                # line_stats is a (context, additions, deletions) tuple.
                _ctx, additions, deletions = p.line_stats
                files.append(
                    DiffFile(
                        path=str(path),
                        change=_change_of(delta),
                        additions=additions,
                        deletions=deletions,
                        patch=p.text or "",
                    )
                )
            return RepositoryDiff(
                commit_hash=commit_hash,
                diff_against=diff_against,
                files=files,
            )
        except CodeReviewError:
            raise
        except (KeyError, ValueError, pygit2.GitError) as exc:
            raise CodeReviewError(f"git error: {exc}") from exc

    # ── review ───────────────────────────────────────────────────────

    def review(
        self,
        *,
        user_id: uuid.UUID,
        tool_id: uuid.UUID,
        git_repo: str,
        commit_hash: str,
        diff_against: str | None = None,
    ) -> ReviewRecord:
        diff = self.diff_repository(
            git_repo=git_repo, commit_hash=commit_hash, diff_against=diff_against
        )
        return self.review_diff(
            user_id=user_id, tool_id=tool_id, git_repo=git_repo, diff=diff
        )

    def review_diff(
        self,
        *,
        user_id: uuid.UUID,
        tool_id: uuid.UUID,
        git_repo: str,
        diff: RepositoryDiff,
    ) -> ReviewRecord:
        """Review an already-extracted diff (e.g. staged builder output)."""
        try:
            findings, summary = self._findings_fn(diff.diff_text, diff.files)
        except CodeReviewError:
            raise
        except Exception as exc:
            raise CodeReviewError(f"LLM findings backend failed: {exc}") from exc

        record = ReviewRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            tool_id=tool_id,
            git_repo=git_repo,
            commit_hash=diff.commit_hash,
            diff_against=diff.diff_against,
            reviewer=self._reviewer,
            findings=list(findings),
            summary=summary,
            overall_score=_score(list(findings)),
        )
        self._reviews[record.id] = record
        return record

    # ── patch pipeline ───────────────────────────────────────────────

    def propose_patch(
        self,
        record: ReviewRecord,
        *,
        target_service: str,
        branch: str = "main",
    ) -> SystemPatchProposal:
        if not record.findings:
            raise CodeReviewError("no findings to propose a patch from")
        worst = max(
            (f.severity for f in record.findings),
            key=lambda s: SEVERITY_WEIGHTS[s],
        )
        patch_type = "security" if worst in {"critical", "high"} else "bugfix"
        diff = self.diff_repository(
            git_repo=record.git_repo,
            commit_hash=record.commit_hash,
            diff_against=record.diff_against,
        )
        proposal = SystemPatchProposal(
            id=uuid.uuid4(),
            target_service=target_service,
            git_repo=record.git_repo,
            branch=branch,
            patch_type=patch_type,
            severity=worst,
            detected_by=self._reviewer,
            findings_json=[
                {
                    "severity": f.severity,
                    "file": f.file,
                    "line": f.line,
                    "title": f.title,
                    "recommendation": f.recommendation,
                    "code_snippet": f.code_snippet,
                }
                for f in record.findings
            ],
            diff_text=diff.diff_text,
            apply_status="proposed",
            min_approval_tier=SYSTEM_PATCH_MIN_TIER,
        )
        return proposal

    # ── storage ──────────────────────────────────────────────────────

    def list_reviews(self, user_id: uuid.UUID) -> list[ReviewRecord]:
        return [r for r in self._reviews.values() if r.user_id == user_id]
