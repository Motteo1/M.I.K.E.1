"""Code Review Service tests (P2-T17, ARCHITECTURE.md §2.15, §3.13, Enhancement 8).

Acceptance: "Mock 10-file PR diff → findings list non-empty; severity
distribution sensible".  The git diff boundary is real pygit2 against a
scratch repo built in tmp_path; the LLM findings extraction is an injected
callable — no real model is touched.  The patch pipeline proposes §2.12
``system_patch`` rows (apply is Tier 3 per §4.3 floor rules).
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

import pygit2
import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

from services.code_review.service import (
    CodeReviewError,
    CodeReviewService,
    DiffFile,
    Finding,
    RepositoryDiff,
    ReviewRecord,
    SystemPatchProposal,
)

# ── scratch repo helpers ─────────────────────────────────────────────


def _commit_all(repo_path: Path, files: dict[str, str], message: str) -> str:
    repo = pygit2.Repository(repo_path)
    index = repo.index
    for name, content in files.items():
        path = repo_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        index.add(name)
    index.write()
    tree = index.write_tree(repo)
    author = pygit2.Signature("Mike Test", "mike@example.com")
    try:
        parent = repo.head.target
        parents = [parent]
    except (KeyError, pygit2.GitError):
        parents = []  # unborn HEAD (first commit)
    commit = repo.create_commit(
        "HEAD", author, author, message, tree, parents
    )
    return str(commit)


def _init_repo(tmp_path: Path) -> Path:
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    pygit2.init_repository(repo_path, bare=False)
    _commit_all(repo_path, {"README.md": "# base\n"}, "init")
    return repo_path


def _make_ten_file_change(repo_path: Path) -> str:
    """Commit a 10-file change; returns the new commit hash."""
    files: dict[str, str] = {}
    for i in range(1, 10):
        files[f"src/module_{i}.py"] = f"x = {i}\n"
    files["src/bad.py"] = "password = 'hunter2'\n"
    return _commit_all(repo_path, files, "add ten files")


# ── fake LLM boundary ───────────────────────────────────────────────


def _fake_llm(
    findings: list[dict[str, Any]], summary: str = "Fake summary"
) -> Callable[[str, list[DiffFile]], tuple[list[Finding], str]]:
    def llm(diff_text: str, files: list[DiffFile]) -> tuple[list[Finding], str]:
        _ = diff_text, files
        return ([Finding(**f) for f in findings], summary)

    return llm


# ── fixtures ─────────────────────────────────────────────────────────


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return _init_repo(tmp_path)


@pytest.fixture()
def commit_hash(repo: Path) -> str:
    return _make_ten_file_change(repo)


def _service(
    llm: Callable[..., Any] | None = None,
) -> CodeReviewService:
    return CodeReviewService(
        findings_fn=llm or _fake_llm([]),
    )


# ── diff extraction ──────────────────────────────────────────────────


class TestDiffExtraction:
    def test_diff_finds_all_changed_files(
        self, repo: Path, commit_hash: str
    ) -> None:
        svc = _service()
        diff = svc.diff_repository(
            git_repo=str(repo), commit_hash=commit_hash, diff_against=None
        )
        assert isinstance(diff, RepositoryDiff)
        assert len(diff.files) == 10
        assert {f.path for f in diff.files} == {
            f"src/module_{i}.py" for i in range(1, 10)
        } | {"src/bad.py"}

    def test_diff_against_parent_by_default(
        self, repo: Path, commit_hash: str
    ) -> None:
        svc = _service()
        diff = svc.diff_repository(git_repo=str(repo), commit_hash=commit_hash)
        assert diff.commit_hash == commit_hash
        assert diff.files[0].patch  # unified diff text present

    def test_diff_against_explicit_ref(self, repo: Path, commit_hash: str) -> None:
        svc = _service()
        diff = svc.diff_repository(
            git_repo=str(repo), commit_hash=commit_hash, diff_against="HEAD~1"
        )
        assert len(diff.files) == 10

    def test_added_lines_extracted(self, repo: Path, commit_hash: str) -> None:
        svc = _service()
        diff = svc.diff_repository(git_repo=str(repo), commit_hash=commit_hash)
        bad = next(f for f in diff.files if f.path == "src/bad.py")
        assert "password = 'hunter2'" in bad.patch

    def test_missing_repo_raises(self) -> None:
        svc = _service()
        with pytest.raises(CodeReviewError):
            svc.diff_repository(git_repo="/nonexistent/repo", commit_hash="abc")

    def test_unknown_commit_raises(self, repo: Path) -> None:
        svc = _service()
        with pytest.raises(CodeReviewError):
            svc.diff_repository(
                git_repo=str(repo), commit_hash="0" * 40
            )


# ── findings extraction ──────────────────────────────────────────────


class TestFindingsExtraction:
    def test_llm_receives_diff_text(self, repo: Path, commit_hash: str) -> None:
        captured: dict[str, Any] = {}

        def llm(diff_text: str, files: list[DiffFile]) -> tuple[list[Finding], str]:
            captured["text"] = diff_text
            captured["files"] = files
            return [], "s"

        svc = _service(llm)
        svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        assert "diff --git" in captured["text"]
        assert len(captured["files"]) == 10

    def test_review_record_populated(
        self, repo: Path, commit_hash: str
    ) -> None:
        findings = [
            {
                "severity": "critical",
                "file": "src/bad.py",
                "line": 1,
                "title": "Hardcoded secret",
                "recommendation": "Use env var",
                "code_snippet": "password = 'hunter2'",
            },
            {
                "severity": "low",
                "file": "src/module_1.py",
                "line": 1,
                "title": "Style nit",
                "recommendation": "Rename x",
                "code_snippet": "x = 1",
            },
        ]
        svc = _service(_fake_llm(findings, "Two issues found"))
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        assert isinstance(record, ReviewRecord)
        assert record.reviewer == "mike"
        assert record.summary == "Two issues found"
        assert len(record.findings) == 2
        assert record.findings[0].severity == "critical"

    def test_severity_validation(self, repo: Path, commit_hash: str) -> None:
        bad = [
            {
                "severity": "catastrophic",
                "file": "f",
                "line": 1,
                "title": "t",
                "recommendation": "r",
            }
        ]
        svc = _service(_fake_llm(bad))
        with pytest.raises(CodeReviewError):
            svc.review(
                user_id=uuid.uuid4(),
                tool_id=uuid.uuid4(),
                git_repo=str(repo),
                commit_hash=commit_hash,
            )

    def test_llm_failure_raises(self, repo: Path, commit_hash: str) -> None:
        def broken(diff_text: str, files: list[DiffFile]) -> tuple[list[Finding], str]:
            raise RuntimeError("ollama down")

        svc = _service(broken)
        with pytest.raises(CodeReviewError):
            svc.review(
                user_id=uuid.uuid4(),
                tool_id=uuid.uuid4(),
                git_repo=str(repo),
                commit_hash=commit_hash,
            )

    def test_severity_distribution_sensible(
        self, repo: Path, commit_hash: str
    ) -> None:
        """Acceptance: 10-file diff → non-empty findings, sane distribution."""
        findings = [
            {
                "severity": sev,
                "file": f"src/module_{i}.py",
                "line": 1,
                "title": f"Issue {i}",
                "recommendation": "Fix",
            }
            for i, sev in enumerate(
                ["critical", "high", "medium", "low", "low",
                 "medium", "low", "high", "medium", "low"],
                start=1,
            )
        ]
        svc = _service(_fake_llm(findings, "mixed severities"))
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        assert len(record.findings) == 10
        dist = record.severity_distribution()
        assert dist["critical"] == 1
        assert dist["high"] == 2
        assert sum(dist.values()) == 10


# ── overall scoring ──────────────────────────────────────────────────


class TestScoring:
    def _record(
        self,
        repo: Path,
        commit_hash: str,
        findings: list[dict[str, Any]],
    ) -> ReviewRecord:
        svc = _service(_fake_llm(findings, "score"))
        return svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )

    def test_clean_diff_scores_100(self, repo: Path, commit_hash: str) -> None:
        record = self._record(repo, commit_hash, [])
        assert record.overall_score == 100

    def test_critical_drops_score_hard(self, repo: Path, commit_hash: str) -> None:
        record = self._record(
            repo,
            commit_hash,
            [
                {
                    "severity": "critical",
                    "file": "f",
                    "line": 1,
                    "title": "t",
                    "recommendation": "r",
                }
            ],
        )
        assert record.overall_score <= 60

    def test_scores_decrease_with_severity(
        self, repo: Path, commit_hash: str
    ) -> None:
        def mk(sev: str) -> ReviewRecord:
            return self._record(
                repo,
                commit_hash,
                [
                    {
                        "severity": sev,
                        "file": "f",
                        "line": 1,
                        "title": "t",
                        "recommendation": "r",
                    }
                ],
            )

        clean = 100
        low = mk("low").overall_score
        medium = mk("medium").overall_score
        high = mk("high").overall_score
        critical = mk("critical").overall_score
        assert clean > low > medium > high > critical

    def test_score_clamped_0_to_100(self, repo: Path, commit_hash: str) -> None:
        many = [
            {
                "severity": "critical",
                "file": f"f{i}",
                "line": 1,
                "title": "t",
                "recommendation": "r",
            }
            for i in range(50)
        ]
        record = self._record(repo, commit_hash, many)
        assert 0 <= record.overall_score <= 100


# ── patch pipeline ───────────────────────────────────────────────────


class TestPatchPipeline:
    def test_findings_propose_system_patch(
        self, repo: Path, commit_hash: str
    ) -> None:
        findings = [
            {
                "severity": "high",
                "file": "src/bad.py",
                "line": 1,
                "title": "Hardcoded secret",
                "recommendation": "Move to env",
            }
        ]
        svc = _service(_fake_llm(findings, "secret found"))
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        proposal = svc.propose_patch(record, target_service="tools-builder")
        assert isinstance(proposal, SystemPatchProposal)
        assert proposal.patch_type == "security"
        assert proposal.severity == "high"
        assert proposal.detected_by == "mike"
        assert proposal.apply_status == "proposed"
        assert proposal.diff_text  # unified diff stored

    def test_patch_type_security_for_critical_high(
        self, repo: Path, commit_hash: str
    ) -> None:
        svc = _service(
            _fake_llm(
                [
                    {
                        "severity": "critical",
                        "file": "f",
                        "line": 1,
                        "title": "t",
                        "recommendation": "r",
                    }
                ]
            )
        )
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        proposal = svc.propose_patch(record, target_service="api-gateway")
        assert proposal.patch_type == "security"
        assert proposal.severity == "critical"

    def test_patch_type_bugfix_for_medium_low(
        self, repo: Path, commit_hash: str
    ) -> None:
        svc = _service(
            _fake_llm(
                [
                    {
                        "severity": "low",
                        "file": "f",
                        "line": 1,
                        "title": "t",
                        "recommendation": "r",
                    }
                ]
            )
        )
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        proposal = svc.propose_patch(record, target_service="api-gateway")
        assert proposal.patch_type == "bugfix"

    def test_no_findings_no_patch(self, repo: Path, commit_hash: str) -> None:
        svc = _service(_fake_llm([]))
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        with pytest.raises(CodeReviewError):
            svc.propose_patch(record, target_service="api-gateway")

    def test_patch_requires_tier3_approval_flag(
        self, repo: Path, commit_hash: str
    ) -> None:
        svc = _service(
            _fake_llm(
                [
                    {
                        "severity": "medium",
                        "file": "f",
                        "line": 1,
                        "title": "t",
                        "recommendation": "r",
                    }
                ]
            )
        )
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
        )
        proposal = svc.propose_patch(record, target_service="api-gateway")
        assert proposal.min_approval_tier == 3  # §4.3 floor: system_patch


# ── storage ──────────────────────────────────────────────────────────


class TestStorage:
    def test_reviews_listed_by_user(self, repo: Path, commit_hash: str) -> None:
        svc = _service(_fake_llm([]))
        u1, u2 = uuid.uuid4(), uuid.uuid4()
        svc.review(user_id=u1, tool_id=uuid.uuid4(), git_repo=str(repo), commit_hash=commit_hash)
        svc.review(user_id=u1, tool_id=uuid.uuid4(), git_repo=str(repo), commit_hash=commit_hash)
        svc.review(user_id=u2, tool_id=uuid.uuid4(), git_repo=str(repo), commit_hash=commit_hash)
        assert len(svc.list_reviews(u1)) == 2
        assert len(svc.list_reviews(u2)) == 1

    def test_record_refs_diff_metadata(self, repo: Path, commit_hash: str) -> None:
        svc = _service(_fake_llm([]))
        record = svc.review(
            user_id=uuid.uuid4(),
            tool_id=uuid.uuid4(),
            git_repo=str(repo),
            commit_hash=commit_hash,
            diff_against="HEAD~1",
        )
        assert record.diff_against == "HEAD~1"
        assert record.commit_hash == commit_hash
