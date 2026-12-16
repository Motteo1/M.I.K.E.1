"""§3.21 Knowledge Curator gateway surface (Phase 7, P7-T03; §8.3).

``POST /api/v1/knowledge/curate`` — the Principal forces a weekly curation run.
JWT-scoped: detectors only see the caller's own Knowledge Bank items.

``auto: true`` is the n8n trigger: it skips with reason
``insufficient_new_items`` while fewer than 50 items have been created since
the last run, so the weekly cron cannot churn empty batches. ``file_exists``
false/true overrides the on-disk orphan probe (false = treat every path as
missing, the deterministic test/degraded mode; omitted = real filesystem).

The duplicates detector's similarity seam is injected at app build time
(``curation_similarity_fn`` on ``create_app``); without it — Chroma
unreachable, or tests running deterministic — duplicates report nothing
and the other three detectors keep working (§8.3 offline contract).

Proposals are approval batches only: merge/archive/gap-note requests land
pending; nothing is merged, archived or written by this route.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from services.knowledge_bank.curator import SimilarityFn

curation_router = APIRouter(
    prefix="/api/v1/knowledge",
    tags=["knowledge"],
    dependencies=[Depends(get_current_user)],
)


class CurateRequest(BaseModel):
    auto: bool = False
    file_exists: bool | None = None


class CurateRunResponse(BaseModel):
    run_id: str
    run_at: str
    skipped: bool = False
    reason: str | None = None
    detectors: dict[str, list[dict[str, Any]]]
    batches_created: list[dict[str, Any]]
    counts: dict[str, int]
    summary_md: str


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


def _similarity_seam(request: Request) -> SimilarityFn | None:
    """§8.3 duplicates seam: None → detector reports nothing (offline mode)."""
    return getattr(request.app.state, "curation_similarity_fn", None)


@curation_router.post("/curate")
def curate_endpoint(
    body: CurateRequest, request: Request, user: CurrentUser
) -> CurateRunResponse:
    from services.knowledge_bank.curator import run_curation

    file_exists_fn: Callable[[str], bool] | None = None
    if body.file_exists is not None:
        answer = body.file_exists
        file_exists_fn = lambda _path: answer  # noqa: E731 — constant override

    result = run_curation(
        _db_engine(request),
        user_id=user["sub"],
        auto=body.auto,
        file_exists_fn=file_exists_fn,
        similarity_fn=_similarity_seam(request),
    )
    return CurateRunResponse(
        run_id=str(result["run_id"]),
        run_at=str(result["run_at"]),
        skipped=bool(result["skipped"]),
        reason=result["reason"],
        detectors=result["detectors"],
        batches_created=result["batches_created"],
        counts=result["counts"],
        summary_md=str(result["summary_md"]),
    )


__all__ = ["CurateRequest", "CurateRunResponse", "curation_router"]
