"""Builder worker — claim ``queued`` jobs, run them, record outcomes.

The gateway only admits work (``POST /api/v1/builder/request`` writes a
``queued`` ``builder_job``); this module is the consumer that actually moves
the §2.8 lifecycle:

    queued --claim--> running --orchestrator--> completed | failed

Claiming is a single atomic statement on PostgreSQL (``FOR UPDATE SKIP
LOCKED``), so several builder containers can run against one database without
double-claiming a row. SQLite (unit harness) uses a compare-and-set update
instead. The worker is single-consumer per container and requeues any
``running`` row at startup — a crash mid-job therefore returns the job to the
queue instead of leaving it stuck. (Scaling out across restarts would need a
lease timestamp column; with one builder container this is sufficient and
documented.)

Every path records an outcome through ``record_builder_outcome`` — including
unexpected exceptions — so a failed job is durable evidence, never a silent
``running`` row.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mike_common.db import Base
from services.builder_agent.job_repo import record_builder_outcome

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from services.builder_agent.orchestrator import JobStatus

__all__ = [
    "BuilderRunError",
    "RunFn",
    "build_run_fn",
    "claim_next_job",
    "requeue_stale",
    "run_once",
]

RunFn = Callable[[dict[str, Any]], "JobStatus"]

DEFAULT_WORKSPACE = "/workspace_out"
DEFAULT_TEST_TIMEOUT_S = 600.0


class BuilderRunError(RuntimeError):
    """A job cannot be executed with the current builder wiring."""


def requeue_stale(engine: Engine) -> int:
    """Return crashed ``running`` rows to the queue (startup recovery)."""
    table = Base.metadata.tables["builder_job"]
    with engine.begin() as conn:
        result = conn.execute(
            table.update().where(table.c.status == "running").values(status="queued")
        )
        return result.rowcount or 0


def claim_next_job(engine: Engine) -> dict[str, Any] | None:
    """Atomically claim the oldest ``queued`` job, marking it ``running``."""
    table = Base.metadata.tables["builder_job"]
    if engine.dialect.name == "postgresql":
        # One statement: the sub-select locks the chosen row and skips rows
        # another worker already holds, so parallel workers never collide.
        from sqlalchemy import text

        sql = text(
            "UPDATE builder_job SET status = 'running' "
            "WHERE id = ("
            "  SELECT id FROM builder_job WHERE status = 'queued' "
            "  ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1"
            ") RETURNING *"
        )
        with engine.begin() as conn:
            row = conn.execute(sql).mappings().first()
            return dict(row) if row is not None else None

    with engine.begin() as conn:
        candidate = conn.execute(
            table.select()
            .where(table.c.status == "queued")
            .order_by(table.c.created_at)
            .limit(1)
        ).fetchone()
        if candidate is None:
            return None
        updated = conn.execute(
            table.update()
            .where(table.c.id == candidate.id, table.c.status == "queued")
            .values(status="running")
        )
        if updated.rowcount != 1:  # lost a race; try again next tick
            return None
        return dict(candidate._mapping)


def _failed(engine: Engine, job_id: Any, message: str) -> None:
    record_builder_outcome(
        engine,
        job_id=job_id,
        status="failed",
        tests_passed=None,
        lint_passed=None,
        build_log=message,
        error_message=message,
    )


def run_once(engine: Engine, run_fn: Callable[[dict[str, Any]], JobStatus]) -> bool:
    """Claim and execute one job. Returns False when the queue is empty."""
    job = claim_next_job(engine)
    if job is None:
        return False

    job_id = job["id"]
    try:
        result = run_fn(job)
    except Exception as exc:
        print(f"[builder_worker] job {job_id} crashed: {exc}", flush=True)
        _failed(engine, job_id, f"builder worker error: {exc}")
        return True

    completed = result.status == "completed"
    record_builder_outcome(
        engine,
        job_id=job_id,
        status="completed" if completed else "failed",
        tests_passed=result.tests_passed,
        lint_passed=result.lint_passed,
        build_log="\n".join(result.logs) or None,
        diff_manifest=dict(result.diff_manifest) or None,
        error_message=None
        if completed
        else (result.logs[-1] if result.logs else "build pipeline failed"),
    )
    print(
        f"[builder_worker] job {job_id} -> {result.status} "
        f"({result.files_count} file(s))",
        flush=True,
    )
    return True


def _write_bytes(path: str, payload: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


def _read_bytes(path: str) -> bytes:
    return Path(path).read_bytes()


def build_run_fn(*, approval_token_fn: Callable[[], str] | None = None) -> RunFn:
    """Assemble the production orchestrator runner.

    Generation/fixing use the offline Ollama endpoint; tests and lint run only
    inside the Docker Proxy sandboxes (§4.5). Each sandbox run needs a fresh
    one-time approval token, so the token is requested per run through
    ``approval_token_fn`` (default: ``MIKE_BUILDER_APPROVAL_TOKEN``). A missing
    token fails the job with the proxy's own message rather than executing
    generated code in the builder container.
    """
    from services.builder_agent.docker_proxy import DockerProxyClient
    from services.builder_agent.generator import LLMFixer, ProjectGenerator
    from services.builder_agent.orchestrator import JobOrchestrator
    from services.builder_agent.sandboxed_runners import (
        SandboxedLintRunner,
        SandboxedTestRunner,
    )

    def _token() -> str:
        if approval_token_fn is not None:
            return approval_token_fn()
        return os.environ.get("MIKE_BUILDER_APPROVAL_TOKEN", "")

    from services.runtime import _secret

    proxy = DockerProxyClient(
        base_url=os.environ.get("MIKE_DOCKER_PROXY_URL", "http://docker-proxy:8000"),
        shared_secret=_secret("builder_api_shared_secret"),
    )
    generator = ProjectGenerator.from_env()
    fixer = LLMFixer.from_env()
    workspace = os.environ.get("MIKE_BUILDER_WORKSPACE", DEFAULT_WORKSPACE)
    timeout_s = float(
        os.environ.get("MIKE_BUILDER_TEST_TIMEOUT_S", str(DEFAULT_TEST_TIMEOUT_S))
    )

    def _test(files: list[Any]) -> Any:
        return SandboxedTestRunner(
            proxy=proxy,
            approval_token=_token(),
            files=files,
            workspace_hint=workspace,
            writer=_write_bytes,
        ).run(timeout_s)

    def _lint(files: list[Any]) -> Any:
        return SandboxedLintRunner(
            proxy=proxy,
            approval_token=_token(),
            files=files,
            workspace_hint=workspace,
            writer=_write_bytes,
        ).run(timeout_s)

    orchestrator = JobOrchestrator(
        generate_fn=lambda command, project: list(
            generator.generate(command, project).files
        ),
        fix_fn=lambda test_result, lint_result, files: fixer.fix(
            test_result, lint_result, files
        ),
        test_fn=_test,
        lint_fn=_lint,
        staging_reader=_read_bytes,
        staging_writer=_write_bytes,
    )

    def _run(job: dict[str, Any]) -> JobStatus:
        return orchestrator.run_job(
            job_id=job["id"],
            command=str(job["command_text"]),
            project_name=str(job["project_name"]),
            staging_workspace=workspace,
            staging_dir=str(job["staging_dir"]),
        )

    return _run
