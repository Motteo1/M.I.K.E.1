"""DB-backed ``PlanRepository`` for the ``agent_plan`` table (§2.16, §3.14).

The planner service is persistence-agnostic (``PlanRepository`` is its seam).
This adapter stores plans in the Core table so a gateway-created plan survives
the request and can be read back / driven by the approval-gated lifecycle.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from mike_common.db import Base

from .service import PlanNotFoundError, PlanRecord, PlanRepository

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.orm import Session

__all__ = ["SqlPlanRepository"]

_TABLE = "agent_plan"


def _to_record(row: Any) -> PlanRecord:
    return PlanRecord(
        id=row.id,
        user_id=row.user_id,
        user_goal=row.user_goal,
        title=row.title,
        status=row.status,
        overall_progress=row.overall_progress,
        plan_steps=list(row.plan_steps or []),
        current_step=row.current_step,
        checkpoint_notes=list(row.checkpoint_notes or []),
        approval_id=row.approval_id,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at or datetime.now(UTC),
    )


class SqlPlanRepository(PlanRepository):
    """Session-backed store for ``agent_plan`` rows."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, plan: PlanRecord) -> PlanRecord:
        table = Base.metadata.tables[_TABLE]
        self._session.execute(
            table.insert().values(
                id=plan.id,
                user_id=plan.user_id,
                user_goal=plan.user_goal,
                title=plan.title,
                status=plan.status,
                overall_progress=plan.overall_progress,
                plan_steps=plan.plan_steps,
                current_step=plan.current_step,
                checkpoint_notes=plan.checkpoint_notes,
                approval_id=plan.approval_id,
                started_at=plan.started_at,
                completed_at=plan.completed_at,
                created_at=plan.created_at,
            )
        )
        self._session.commit()
        return plan

    def get(self, plan_id: uuid.UUID, user_id: uuid.UUID) -> PlanRecord | None:
        table = Base.metadata.tables[_TABLE]
        row = self._session.execute(
            table.select()
            .where(table.c.id == plan_id)
            .where(table.c.user_id == user_id)
        ).fetchone()
        return _to_record(row) if row is not None else None

    def list_for_user(
        self, user_id: uuid.UUID, status: str | None = None
    ) -> list[PlanRecord]:
        table = Base.metadata.tables[_TABLE]
        stmt = table.select().where(table.c.user_id == user_id)
        if status is not None:
            stmt = stmt.where(table.c.status == status)
        rows = self._session.execute(stmt.order_by(table.c.created_at.desc())).fetchall()
        return [_to_record(row) for row in rows]

    def update(self, plan: PlanRecord) -> PlanRecord:
        table = Base.metadata.tables[_TABLE]
        result: Any = self._session.execute(
            table.update()
            .where(table.c.id == plan.id)
            .values(
                title=plan.title,
                status=plan.status,
                overall_progress=plan.overall_progress,
                plan_steps=plan.plan_steps,
                current_step=plan.current_step,
                checkpoint_notes=plan.checkpoint_notes,
                approval_id=plan.approval_id,
                started_at=plan.started_at,
                completed_at=plan.completed_at,
            )
        )
        if result.rowcount != 1:
            self._session.rollback()
            raise PlanNotFoundError(str(plan.id))
        self._session.commit()
        return plan
