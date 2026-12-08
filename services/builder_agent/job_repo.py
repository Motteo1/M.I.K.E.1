"""Durable ``builder_job`` persistence (§2.8 lifecycle).

Item 3 of the robustness hardening band. The orchestrator's lifecycle
previously ended in memory: ``deploy.py`` could only *update* a row inserted
elsewhere, and a *failed* pipeline attempt left no durable record — no
diagnostics trail, no §4.7-grade evidence of the attempt.

``job_repo`` closes that gap with three Core-table operations (same harness
contract as ``deploy.py``: SQLite unit harness + PostgreSQL production):

  - ``create_builder_job`` — insert the ``queued`` row with the §2.8 columns
    (command_text, staging_dir, risk/urgency/scope scores, scope_breakdown
    JSONB, optional tool/approval FK links);
  - ``record_builder_outcome`` — terminal write mapping an orchestrator
    outcome onto the row: status ``completed|failed``, tests/lint flags,
    build_log, ``diff_manifest`` (path→sha256), ``error_message``,
    ``completed_at``;
  - ``get_builder_job`` — read-back for the API surface.

Failure semantics: ``record_builder_outcome`` on an unknown job_id raises
``JobNotFoundError`` (a caller that reports an outcome for a job it never
created is a wiring bug, not a silent no-op).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from mike_common.db import Base

if TYPE_CHECKING:
    import uuid

    from sqlalchemy.engine import Engine

__all__ = [
    "JobNotFoundError",
    "create_builder_job",
    "get_builder_job",
    "list_builder_jobs",
    "record_builder_outcome",
]

_TABLE = "builder_job"

# §2.8 builder_job.status lifecycle states this module writes.
_VALID_OUTCOMES = frozenset({"completed", "failed"})


class JobNotFoundError(LookupError):
    """Outcome reported for a builder_job that was never created."""


def create_builder_job(
    engine: Engine,
    *,
    job_id: uuid.UUID,
    user_id: uuid.UUID,
    command_text: str,
    project_name: str,
    staging_dir: str,
    risk_score: float,
    urgency_score: float,
    scope_score: float,
    scope_breakdown: dict[str, Any],
    tool_id: uuid.UUID | None = None,
    approval_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Insert the ``queued`` builder_job row; returns its identity dict."""
    from mike_common.db.types import JSONText  # noqa: F401  (model registration)

    table = Base.metadata.tables[_TABLE]
    with engine.begin() as conn:
        conn.execute(
            table.insert().values(
                id=job_id,
                user_id=user_id,
                tool_id=tool_id,
                command_text=command_text,
                project_name=project_name,
                staging_dir=staging_dir,
                risk_score=risk_score,
                urgency_score=urgency_score,
                scope_score=scope_score,
                scope_breakdown=scope_breakdown,
                status="queued",
                approval_id=approval_id,
            )
        )
    return {
        "job_id": job_id,
        "user_id": user_id,
        "project_name": project_name,
        "staging_dir": staging_dir,
        "status": "queued",
        "created_at": datetime.now(UTC),
    }


def record_builder_outcome(
    engine: Engine,
    *,
    job_id: uuid.UUID,
    status: str,
    tests_passed: bool | None,
    lint_passed: bool | None,
    build_log: str | None = None,
    diff_manifest: dict[str, str] | None = None,
    error_message: str | None = None,
) -> None:
    """Terminal write for one orchestrator outcome (completed | failed)."""
    if status not in _VALID_OUTCOMES:
        raise ValueError(f"outcome status must be one of {sorted(_VALID_OUTCOMES)}, got {status!r}")

    table = Base.metadata.tables[_TABLE]
    values: dict[str, Any] = {
        "status": status,
        "tests_passed": tests_passed,
        "lint_passed": lint_passed,
        "completed_at": datetime.now(UTC),
    }
    if build_log is not None:
        values["build_log"] = build_log
    if diff_manifest is not None:
        values["diff_manifest"] = diff_manifest
    if error_message is not None:
        values["error_message"] = error_message

    with engine.begin() as conn:
        result = conn.execute(
            table.update().where(table.c.id == job_id).values(**values)
        )
        if result.rowcount == 0:
            raise JobNotFoundError(f"builder_job {job_id} not found")


def _row_dict(row: Any) -> dict[str, Any]:
    return {
        "job_id": row.id,
        "user_id": row.user_id,
        "tool_id": row.tool_id,
        "command_text": row.command_text,
        "project_name": row.project_name,
        "staging_dir": row.staging_dir,
        "risk_score": row.risk_score,
        "urgency_score": row.urgency_score,
        "scope_score": row.scope_score,
        "scope_breakdown": row.scope_breakdown,
        "status": row.status,
        "tests_passed": row.tests_passed,
        "lint_passed": row.lint_passed,
        "build_log": row.build_log,
        "diff_manifest": row.diff_manifest,
        "error_message": row.error_message,
        "approval_id": row.approval_id,
        "created_at": row.created_at,
        "completed_at": row.completed_at,
    }


def get_builder_job(engine: Engine, job_id: uuid.UUID) -> dict[str, Any] | None:
    """Read one builder_job row back as a plain dict (None if absent)."""
    table = Base.metadata.tables[_TABLE]
    with engine.connect() as conn:
        row = conn.execute(table.select().where(table.c.id == job_id)).fetchone()
    return None if row is None else _row_dict(row)


def list_builder_jobs(
    engine: Engine,
    *,
    user_id: uuid.UUID,
    status: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Newest-first jobs for one user, optionally filtered by status."""
    table = Base.metadata.tables[_TABLE]
    stmt = table.select().where(table.c.user_id == user_id)
    if status:
        stmt = stmt.where(table.c.status == status)
    stmt = stmt.order_by(table.c.created_at.desc()).limit(max(1, min(limit, 50)))
    with engine.connect() as conn:
        rows = conn.execute(stmt).fetchall()
    return [_row_dict(row) for row in rows]
