"""§3.22 Reflection gateway surface (Phase 7, P7-T04; ARCHITECTURE.md §8.4).

``POST /api/v1/reflection/run?period=day|week`` — manual reflection, JWT-scoped
to the caller. The entry is Tier 0 (always returned); saving it to the
Knowledge Bank is a Tier 1 ``journal_save`` proposal that stays pending until
the Principal decides.

``GET /api/v1/reflection/entries`` — the caller's own entries, newest first, so
the Principal can view them without approving the save.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..dependencies import CurrentUser, get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

reflection_router = APIRouter(
    prefix="/api/v1/reflection",
    tags=["reflection"],
    dependencies=[Depends(get_current_user)],
)

MAX_ENTRIES = 50


class ReflectionEntry(BaseModel):
    entry_id: str
    period: str
    period_start: str
    period_end: str
    content_md: str
    sentiment: str
    cited_metrics: dict[str, Any]
    approval_id: str | None = None
    word_count: int


class ReflectionEntries(BaseModel):
    entries: list[ReflectionEntry]


def _db_engine(request: Request) -> Any:
    factory: Callable[[], Any] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory().get_bind()


@reflection_router.post("/run")
def run_reflection_endpoint(
    request: Request,
    user: CurrentUser,
    period: Literal["day", "week"] = "day",
    propose_save: bool = True,
) -> ReflectionEntry:
    from services.analytics_service.reflection import run_reflection

    result = run_reflection(
        _db_engine(request),
        user_id=user["sub"],
        period=period,
        propose_save=propose_save,
    )
    return ReflectionEntry(**result)


@reflection_router.get("/entries")
def list_entries_endpoint(request: Request, user: CurrentUser) -> ReflectionEntries:
    from sqlalchemy import select

    from mike_common.db import Base

    table = Base.metadata.tables["journal_entry"]
    engine = _db_engine(request)
    with engine.connect() as conn:
        rows = conn.execute(
            select(table)
            .where(table.c.user_id == _user_uuid(user["sub"]))
            .order_by(table.c.period_start.desc())
            .limit(MAX_ENTRIES)
        ).mappings().fetchall()
    return ReflectionEntries(
        entries=[
            ReflectionEntry(
                entry_id=str(row["id"]),
                period=str(row["period"]),
                period_start=row["period_start"].isoformat(),
                period_end=row["period_end"].isoformat(),
                content_md=str(row["content_md"]),
                sentiment=str(row["sentiment"]),
                cited_metrics=_load_cited(row["cited_metrics"]),
                approval_id=str(row["approval_id"]) if row["approval_id"] else None,
                word_count=len(str(row["content_md"]).split()),
            )
            for row in rows
        ]
    )


def _user_uuid(sub: str) -> Any:
    import uuid as _uuid

    return _uuid.UUID(sub)


def _load_cited(raw: Any) -> dict[str, Any]:
    import json

    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


__all__ = ["ReflectionEntries", "ReflectionEntry", "reflection_router"]
