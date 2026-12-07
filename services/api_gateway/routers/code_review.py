"""§3.13 Code Review gateway surface.

``POST /api/v1/code-review/run`` reviews a registered tool's source checkout:
pygit2 diff → findings seam → deterministic score → ``code_review`` row.

The gateway resolves the checkout from, in order, an absolute
``registered_tool.repository_url`` or ``MIKE_CODE_REVIEW_REPO_ROOT`` +
``project_slug``. No checkout on the gateway means a 409 with an explicit
detail — never a silent empty review. Applying suggestions stays Tier 3
(human-only, §4.3), so this surface stops at the review.
"""

from __future__ import annotations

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

    from services.code_review.service import DiffFile, Finding

router = APIRouter(
    prefix="/api/v1/code-review",
    tags=["code-review"],
    dependencies=[Depends(get_current_user)],
)

DEFAULT_REPO_ROOT = "/builder-workspace"


class CodeReviewRunRequest(BaseModel):
    tool_id: uuid.UUID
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


def _repo_path(row: Any) -> Path | None:
    url = str(getattr(row, "repository_url", "") or "")
    candidates: list[Path] = []
    if url.startswith("file://"):
        candidates.append(Path(url.removeprefix("file://")))
    elif url.startswith("/"):
        candidates.append(Path(url))
    root = os.environ.get("MIKE_CODE_REVIEW_REPO_ROOT", DEFAULT_REPO_ROOT)
    slug = str(getattr(row, "project_slug", "") or "")
    if root and slug:
        candidates.append(Path(root) / slug)
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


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
        repo_path = _repo_path(tool)
        if repo_path is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "No source checkout is reachable for this tool; set "
                    "MIKE_CODE_REVIEW_REPO_ROOT (default "
                    f"{DEFAULT_REPO_ROOT}) and lay out <root>/<project_slug>"
                ),
            )
        commit = body.commit_hash
        if commit is None:
            try:
                commit = str(pygit2.Repository(str(repo_path)).head.target)
            except pygit2.GitError as exc:
                raise HTTPException(
                    status_code=409, detail=f"Repository has no commits: {exc}"
                ) from exc

        findings_fn: Any = getattr(
            request.app.state, "code_review_findings_fn", None
        ) or _offline_findings
        service = CodeReviewService(findings_fn=findings_fn)
        try:
            record = service.review(
                user_id=_user_id(user),
                tool_id=body.tool_id,
                git_repo=str(repo_path),
                commit_hash=commit,
                diff_against=body.diff_against,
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
        return CodeReviewRunResponse(
            review_id=record.id,
            tool_id=record.tool_id,
            commit_hash=record.commit_hash,
            diff_against=record.diff_against,
            reviewer=record.reviewer,
            overall_score=record.overall_score,
            findings=[
                CodeReviewFindingOut(
                    severity=f.severity,
                    file=f.file,
                    line=f.line,
                    title=f.title,
                    recommendation=f.recommendation,
                    code_snippet=f.code_snippet,
                )
                for f in record.findings
            ],
            severity_distribution=record.severity_distribution(),
            summary=record.summary,
        )
    finally:
        session.close()


__all__ = ["CodeReviewRunRequest", "CodeReviewRunResponse", "router"]
