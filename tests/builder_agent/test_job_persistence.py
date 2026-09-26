"""Item 3: durable ``builder_job`` persistence (§2.8 lifecycle tail).

The orchestrator's lifecycle currently ends in memory: a completed job's
row is only inserted later by ``deploy.py`` (e2e wiring), and a *failed*
pipeline attempt leaves no durable record at all — no diagnostics trail,
no §4.7-grade evidence of the attempt.

``services/builder_agent/job_repo.py`` adds:

  - ``create_builder_job(engine, ...)`` — insert the queued row (status
    starts ``queued``), mirroring §2.8 columns (risk/urgency/scope scores,
    scope_breakdown JSONB, staging_dir);
  - ``record_builder_outcome(engine, ...)`` — terminal write that maps a
    :class:`JobStatus` outcome onto the row: status
    ``completed|failed|deployed``, tests/lint pass flags, build_log, and
    ``diff_manifest`` (generated-file path→sha256 map);
  - ``get_builder_job(engine, job_id)`` — read-back for the API surface.

Core-table writes only (same harness contract as deploy.py: SQLite unit
harness + PostgreSQL production). Red-first: verified against the
pre-Item-3 tree (no job_repo module exists).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from mike_common.db import Base


@pytest.fixture()
def engine() -> Any:
    eng = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


def _files(n: int = 2) -> dict[str, str]:
    return {f"app_{i}.py": f"# file {i}\n" for i in range(n)}


# ── create ───────────────────────────────────────────────────────────────


class TestCreateBuilderJob:
    def test_module_exists(self) -> None:
        from services.builder_agent.job_repo import create_builder_job  # noqa: F401

    def test_creates_row_with_defaults(self, engine: Any) -> None:
        from services.builder_agent.job_repo import create_builder_job

        job_id = uuid.uuid4()
        user_id = uuid.uuid4()
        row = create_builder_job(
            engine,
            job_id=job_id,
            user_id=user_id,
            command_text="build an expense tracker",
            project_name="expense",
            staging_dir="/mike/builder-workspace/x",
            risk_score=0.4,
            urgency_score=0.3,
            scope_score=0.2,
            scope_breakdown={"ports": [], "volumes": [], "network": []},
        )
        assert row["job_id"] == job_id
        assert row["status"] == "queued"
        assert row["created_at"] is not None

    def test_persists_across_sessions(self, engine: Any) -> None:
        from services.builder_agent.job_repo import create_builder_job, get_builder_job

        job_id = uuid.uuid4()
        create_builder_job(
            engine,
            job_id=job_id,
            user_id=uuid.uuid4(),
            command_text="survives restart",
            project_name="p",
            staging_dir="/s",
            risk_score=0.1,
            urgency_score=0.1,
            scope_score=0.1,
            scope_breakdown={"ports": ["8080"], "volumes": [], "network": []},
        )
        loaded = get_builder_job(engine, job_id)
        assert loaded is not None
        assert loaded["command_text"] == "survives restart"
        assert loaded["scope_breakdown"] == {"ports": ["8080"], "volumes": [], "network": []}
        assert loaded["status"] == "queued"

    def test_optional_tool_and_approval_links(self, engine: Any) -> None:
        from services.builder_agent.job_repo import create_builder_job, get_builder_job

        job_id = uuid.uuid4()
        approval_id = uuid.uuid4()
        create_builder_job(
            engine,
            job_id=job_id,
            user_id=uuid.uuid4(),
            command_text="t",
            project_name="p",
            staging_dir="/s",
            risk_score=0.1,
            urgency_score=0.1,
            scope_score=0.1,
            scope_breakdown={"ports": [], "volumes": [], "network": []},
            approval_id=approval_id,
        )
        loaded = get_builder_job(engine, job_id)
        assert loaded is not None
        assert loaded["approval_id"] == approval_id
        assert loaded["tool_id"] is None


# ── record outcome ───────────────────────────────────────────────────────


class TestRecordBuilderOutcome:
    def _create(self, engine: Any) -> uuid.UUID:
        from services.builder_agent.job_repo import create_builder_job

        job_id = uuid.uuid4()
        create_builder_job(
            engine,
            job_id=job_id,
            user_id=uuid.uuid4(),
            command_text="build a blog",
            project_name="blog",
            staging_dir="/mike/builder-workspace/x",
            risk_score=0.2,
            urgency_score=0.2,
            scope_score=0.2,
            scope_breakdown={"ports": [], "volumes": [], "blob": 1},
        )
        return job_id

    def test_completed_outcome_persists(self, engine: Any) -> None:
        from services.builder_agent.job_repo import (
            get_builder_job,
            record_builder_outcome,
        )

        job_id = self._create(engine)
        manifest = {"app.py": "a" * 64, "test_app.py": "b" * 64}
        record_builder_outcome(
            engine,
            job_id=job_id,
            status="completed",
            tests_passed=True,
            lint_passed=True,
            build_log="[analyze/completed] ok\n[stage/completed] 2 file(s)",
            diff_manifest=manifest,
        )
        loaded = get_builder_job(engine, job_id)
        assert loaded is not None
        assert loaded["status"] == "completed"
        assert loaded["tests_passed"] is True
        assert loaded["lint_passed"] is True
        assert loaded["completed_at"] is not None
        assert loaded["diff_manifest"] == manifest
        assert "stage" in (loaded["build_log"] or "")

    def test_failed_outcome_records_error(self, engine: Any) -> None:
        from services.builder_agent.job_repo import get_builder_job, record_builder_outcome

        job_id = self._create(engine)
        record_builder_outcome(
            engine,
            job_id=job_id,
            status="failed",
            tests_passed=False,
            lint_passed=None,
            build_log="[test/failed] 1 failed",
            error_message="build pipeline failed",
        )
        loaded = get_builder_job(engine, job_id)
        assert loaded is not None
        assert loaded["status"] == "failed"
        assert loaded["tests_passed"] is False
        assert loaded["error_message"] == "build pipeline failed"
        assert loaded["completed_at"] is not None

    def test_error_message_optional(self, engine: Any) -> None:
        from services.builder_agent.job_repo import get_builder_job, record_builder_outcome

        job_id = self._create(engine)
        record_builder_outcome(
            engine,
            job_id=job_id,
            status="completed",
            tests_passed=True,
            lint_passed=True,
            build_log="ok",
        )
        loaded = get_builder_job(engine, job_id)
        assert loaded is not None
        assert loaded["error_message"] is None

    def test_get_unknown_job_returns_none(self, engine: Any) -> None:
        from services.builder_agent.job_repo import get_builder_job

        assert get_builder_job(engine, uuid.uuid4()) is None
