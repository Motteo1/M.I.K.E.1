"""Builder worker: claim → run → record (§2.8 lifecycle consumer)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from mike_common.db import Base
from services.builder_agent.job_repo import create_builder_job, get_builder_job
from services.builder_agent.orchestrator import JobStatus
from services.builder_agent.worker import (
    builder_staging_dir,
    claim_next_job,
    issue_sandbox_token,
    requeue_stale,
    run_once,
)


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


def _create(engine: Any, name: str = "demo") -> uuid.UUID:
    job_id = uuid.uuid4()
    create_builder_job(
        engine,
        job_id=job_id,
        user_id=uuid.uuid4(),
        command_text=f"build {name}",
        project_name=name,
        staging_dir=f"/workspace_in/{name}",
        risk_score=0.1,
        urgency_score=0.1,
        scope_score=0.1,
        scope_breakdown={},
    )
    return job_id


def _row(engine: Any, job_id: uuid.UUID) -> dict[str, Any]:
    row = get_builder_job(engine, job_id)
    assert row is not None
    return row


def _status(job_id: uuid.UUID, status: str = "completed") -> JobStatus:
    return JobStatus(
        job_id=job_id,
        status=status,
        progress_pct=100,
        current_stage="staged" if status == "completed" else "build",
        risk_score=0.1,
        scope_breakdown={},
        tests_passed=True,
        lint_passed=True,
        files_count=2,
        logs=["[stage/completed] 2 file(s) staged hash-verified"],
        diff_manifest={"main.py": "a" * 64, "test_main.py": "b" * 64},
    )


class TestClaim:
    def test_claims_oldest_and_marks_running(self, engine: Any) -> None:
        first = _create(engine, "one")
        _create(engine, "two")

        claimed = claim_next_job(engine)
        assert claimed is not None
        assert claimed["id"] == first
        assert _row(engine, first)["status"] == "running"

        second = claim_next_job(engine)
        assert second is not None and second["id"] != first

        assert claim_next_job(engine) is None

    def test_requeues_interrupted_running_jobs(self, engine: Any) -> None:
        job_id = _create(engine)
        assert claim_next_job(engine) is not None
        assert requeue_stale(engine) == 1
        assert _row(engine, job_id)["status"] == "queued"
        assert claim_next_job(engine) is not None


class TestRunOnce:
    def test_records_completed_outcome(self, engine: Any) -> None:
        job_id = _create(engine)

        def run(job: dict[str, Any]) -> JobStatus:
            assert job["id"] == job_id
            return _status(job_id)

        assert run_once(engine, run) is True
        row = _row(engine, job_id)
        assert row["status"] == "completed"
        assert row["tests_passed"] is True and row["lint_passed"] is True
        assert row["diff_manifest"] == {"main.py": "a" * 64, "test_main.py": "b" * 64}
        assert "staged hash-verified" in row["build_log"]
        assert row["completed_at"] is not None

    def test_empty_queue_returns_false(self, engine: Any) -> None:
        assert run_once(engine, lambda job: _status(job["id"])) is False

    def test_pipeline_failure_is_recorded(self, engine: Any) -> None:
        job_id = _create(engine)

        def run(job: dict[str, Any]) -> JobStatus:
            status = _status(job["id"], status="failed")
            status.tests_passed = False
            status.logs = ["[failed/failed] build pipeline failed"]
            return status

        run_once(engine, run)
        row = _row(engine, job_id)
        assert row["status"] == "failed"
        assert row["tests_passed"] is False
        assert row["error_message"] == "[failed/failed] build pipeline failed"

    def test_crash_is_recorded_not_left_running(self, engine: Any) -> None:
        job_id = _create(engine)

        def boom(job: dict[str, Any]) -> JobStatus:
            raise RuntimeError("sandbox unavailable")

        assert run_once(engine, boom) is True
        row = _row(engine, job_id)
        assert row["status"] == "failed"
        assert "sandbox unavailable" in row["error_message"]

    def test_issues_one_time_tier1_sandbox_token(self, engine: Any) -> None:
        import hashlib

        _create(engine)
        job = claim_next_job(engine)
        assert job is not None
        token = issue_sandbox_token(engine, job)
        assert token

        with engine.connect() as conn:
            row = conn.execute(
                Base.metadata.tables["approval_request"].select()
            ).fetchone()
        assert row is not None
        assert row.status == "approved" and row.tier == 1
        assert row.action_type == "builder_sandbox_run"
        assert row.requester == job["user_id"]
        assert row.approval_token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert row.expires_at is not None

    def test_builder_staging_re_roots_the_job_directory(self) -> None:
        assert (
            builder_staging_dir("/workspace_in/demo-abc12345", "/workspace_stage")
            == "/workspace_stage/demo-abc12345"
        )

    def test_runtime_registers_builder_as_a_worker(self) -> None:
        from services.runtime import KEEPALIVE_SERVICES, WORKER_SERVICES

        assert WORKER_SERVICES["builder_agent"].endswith("runtime_worker")
        assert "builder_agent" not in KEEPALIVE_SERVICES
