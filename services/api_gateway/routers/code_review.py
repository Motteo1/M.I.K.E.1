"""§3.13 Code Review gateway surface.

``POST /api/v1/code-review/run`` reviews a registered tool's source:
pygit2 diff (or the staged builder output) → findings seam → deterministic
score → ``code_review`` row.

The gateway resolves the source from, in order, the builder job's
``staging_dir`` (``job_id`` from the trigger), an absolute
``registered_tool.repository_url``, or ``MIKE_CODE_REVIEW_REPO_ROOT`` +
``project_slug``. Git checkouts are diffed against a commit; a plain staging
directory is reviewed as added files (commit_hash ``staging-<digest>``).
Neither reachable means a 409 with an explicit detail — never a silent empty
review. Applying suggestions stays Tier 3 (human-only, §4.3).
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

    from services.code_review.service import DiffFile, Finding, RepositoryDiff

router = APIRouter(
    prefix="/api/v1/code-review",
    tags=["code-review"],
    dependencies=[Depends(get_current_user)],
)

DEFAULT_REPO_ROOT = "/workspace_in"

# Staged output review bounds: enough for a builder project, small enough to
# keep the review model call and the derived patch text bounded.
MAX_STAGED_FILES = 200
MAX_STAGED_BYTES = 512 * 1024


class CodeReviewRunRequest(BaseModel):
    tool_id: uuid.UUID
    job_id: uuid.UUID | None = None
    commit_hash: str | None = None
    diff_against: str | None = None


class CodeReviewFindingOut(BaseModel):
    severity: str
    file: str
    line: int
    title: str
    recommendation: str
    code_snippet: str = ""


class CodeReviewRunResponse(BaseModel):
    review_id: uuid.UUID
    tool_id: uuid.UUID
    commit_hash: str
    diff_against: str | None = None
    reviewer: str
    overall_score: int
    findings: list[CodeReviewFindingOut]
    severity_distribution: dict[str, int]
    summary: str


def _session(request: Request) -> Session:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory()


def _user_id(user: CurrentUser) -> uuid.UUID:
    try:
        return uuid.UUID(user.get("sub", ""))
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Unknown principal") from exc


def _offline_findings(
    diff_text: str, files: list[DiffFile]
) -> tuple[list[Finding], str]:
    """Deterministic reviewer: report the structural diff, invent no findings."""
    additions = sum(f.additions for f in files)
    deletions = sum(f.deletions for f in files)
    summary = (
        f"Offline structural review: {len(files)} changed file(s), "
        f"+{additions}/-{deletions}. No model reviewer is configured, so no "
        "semantic findings are inferred."
    )
    return [], summary


def _staged_dir(session: Session, tool_id: uuid.UUID, job_id: uuid.UUID | None) -> Path | None:
    """The builder job's staging directory, when it exists on this host."""
    from mike_common.db import Base

    table = Base.metadata.tables["builder_job"]
    stmt = table.select().where(table.c.tool_id == tool_id)
    if job_id is not None:
        stmt = stmt.where(table.c.id == job_id)
    row = session.execute(
        stmt.order_by(table.c.created_at.desc()).limit(1)
    ).fetchone()
    staging = str(getattr(row, "staging_dir", "") or "")
    if staging and Path(staging).is_dir():
        return Path(staging)
    return None


def _resolve_checkout(
    session: Session, tool: Any, job_id: uuid.UUID | None
) -> tuple[Path, bool] | None:
    """(path, is_git_checkout) for the first reviewable source location."""
    url = str(getattr(tool, "repository_url", "") or "")
    candidates: list[Path] = []
    staged = _staged_dir(session, tool.id, job_id)
    if staged is not None:
        candidates.append(staged)
    if url.startswith("file://"):
        candidates.append(Path(url.removeprefix("file://")))
    elif url.startswith("/"):
        candidates.append(Path(url))
    root = os.environ.get("MIKE_CODE_REVIEW_REPO_ROOT", DEFAULT_REPO_ROOT)
    slug = str(getattr(tool, "project_slug", "") or "")
    if root and slug:
        candidates.append(Path(root) / slug)
    for candidate in candidates:
        if candidate.is_dir():
            return candidate, (candidate / ".git").exists()
    return None


def _staged_diff(directory: Path) -> RepositoryDiff:
    """Treat a staging directory as added files so it can be reviewed."""
    from services.code_review.service import DiffFile, RepositoryDiff

    files: list[DiffFile] = []
    digests: list[str] = []
    total_bytes = 0
    for path in sorted(p for p in directory.rglob("*") if p.is_file()):
        rel = path.relative_to(directory).as_posix()
        if rel.startswith(".git/") or len(files) >= MAX_STAGED_FILES:
            continue
        try:
            raw = path.read_bytes()
            if total_bytes + len(raw) > MAX_STAGED_BYTES:
                continue
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        total_bytes += len(raw)
        digests.append(f"{rel}:{hashlib.sha256(raw).hexdigest()}")
        lines = text.splitlines()
        patch = (
            f"--- /dev/null\n+++ b/{rel}\n@@ -0,0 +1,{len(lines)} @@\n"
            + "\n".join(f"+{line}" for line in lines)
        )
        files.append(
            DiffFile(
                path=rel,
                change="added",
                additions=len(lines),
                deletions=0,
                patch=patch,
            )
        )
    # Content-addressed, not path/count: editing a staged file must mint a
    # new commit_hash so the previous review cannot be reused.
    digest = hashlib.sha256("\n".join(digests).encode()).hexdigest()
    return RepositoryDiff(
        commit_hash=f"staging-{digest[:40]}", diff_against=None, files=files
    )


def _existing_review(
    session: Session, tool_id: uuid.UUID, commit_hash: str
) -> Any | None:
    """Idempotency: the 15-minute trigger must not re-review a commit."""
    from sqlalchemy import select

    from mike_common.db.models.codereview import CodeReview

    return session.execute(
        select(CodeReview)
        .where(
            CodeReview.tool_id == tool_id,
            CodeReview.commit_hash == commit_hash,
        )
        .order_by(CodeReview.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def _response(
    *,
    review_id: uuid.UUID,
    tool_id: uuid.UUID,
    commit_hash: str,
    diff_against: str | None,
    reviewer: str,
    overall_score: int,
    findings: list[dict[str, Any]],
    summary: str,
) -> CodeReviewRunResponse:
    distribution: dict[str, int] = {
        "critical": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
    }
    for finding in findings:
        severity = str(finding.get("severity", ""))
        distribution[severity] = distribution.get(severity, 0) + 1
    return CodeReviewRunResponse(
        review_id=review_id,
        tool_id=tool_id,
        commit_hash=commit_hash,
        diff_against=diff_against,
        reviewer=reviewer,
        overall_score=overall_score,
        findings=[CodeReviewFindingOut(**finding) for finding in findings],
        severity_distribution=distribution,
        summary=summary,
    )


def _row_response(row: Any) -> CodeReviewRunResponse:
    return _response(
        review_id=row.id,
        tool_id=row.tool_id,
        commit_hash=row.commit_hash,
        diff_against=row.diff_against,
        reviewer=row.reviewer,
        overall_score=row.overall_score,
        findings=list(row.findings or []),
        summary=row.summary,
    )


@router.post("/run")
def run_review(
    body: CodeReviewRunRequest,
    request: Request,
    user: CurrentUser,
) -> CodeReviewRunResponse:
    """Review the current diff of a registered tool and persist the result."""
    import pygit2

    from mike_common.db.models.codereview import CodeReview
    from mike_common.db.models.tools_builder import RegisteredTool
    from services.code_review.service import CodeReviewError, CodeReviewService

    session = _session(request)
    try:
        tool = session.get(RegisteredTool, body.tool_id)
        if tool is None:
            raise HTTPException(status_code=404, detail="Registered tool not found")
        checkout = _resolve_checkout(session, tool, body.job_id)
        if checkout is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "No reviewable source for this tool: the builder job has "
                    "no staged files on the gateway, repository_url is not a "
                    "local path, and <MIKE_CODE_REVIEW_REPO_ROOT "
                    f"(default {DEFAULT_REPO_ROOT})>/<project_slug> is absent"
                ),
            )
        source_path, is_git = checkout

        findings_fn: Any = getattr(
            request.app.state, "code_review_findings_fn", None
        ) or _offline_findings
        service = CodeReviewService(findings_fn=findings_fn)
        if is_git:
            commit = body.commit_hash
            if commit is None:
                try:
                    commit = str(pygit2.Repository(str(source_path)).head.target)
                except pygit2.GitError as exc:
                    raise HTTPException(
                        status_code=409, detail=f"Repository has no commits: {exc}"
                    ) from exc
            previous = _existing_review(session, body.tool_id, commit)
            if previous is not None:
                return _row_response(previous)
            try:
                record = service.review(
                    user_id=_user_id(user),
                    tool_id=body.tool_id,
                    git_repo=str(source_path),
                    commit_hash=commit,
                    diff_against=body.diff_against,
                )
            except CodeReviewError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        else:
            staged = _staged_diff(source_path)
            if not staged.files:
                raise HTTPException(
                    status_code=409,
                    detail=f"No reviewable files in staged output {source_path}",
                )
            previous = _existing_review(session, body.tool_id, staged.commit_hash)
            if previous is not None:
                return _row_response(previous)
            try:
                record = service.review_diff(
                    user_id=_user_id(user),
                    tool_id=body.tool_id,
                    git_repo=str(source_path),
                    diff=staged,
                )
            except CodeReviewError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        session.add(
            CodeReview(
                id=record.id,
                user_id=record.user_id,
                tool_id=record.tool_id,
                git_repo=record.git_repo,
                commit_hash=record.commit_hash,
                diff_against=record.diff_against,
                reviewer=record.reviewer,
                findings=[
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
                summary=record.summary,
                overall_score=record.overall_score,
                created_at=record.created_at,
            )
        )
        session.commit()
        return _response(
            review_id=record.id,
            tool_id=record.tool_id,
            commit_hash=record.commit_hash,
            diff_against=record.diff_against,
            reviewer=record.reviewer,
            overall_score=record.overall_score,
            findings=[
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
            summary=record.summary,
        )
    finally:
        session.close()


__all__ = ["CodeReviewRunRequest", "CodeReviewRunResponse", "router"]
