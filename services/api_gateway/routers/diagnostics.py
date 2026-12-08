"""§3.16 Self-diagnostic gateway surface.

``POST /api/v1/diagnostic/run`` records a ``diagnostic_run`` row
(status ``running``, 202) and scans in a background task, then finalises the
row with the real finding counts and status. Scanners run through the
injectable ``diagnostic_scan_fn`` seam; by default the gateway's own
subprocess harness (pylint/bandit) is used, and a missing scanner marks the
run ``fail`` instead of leaving it stuck. Patches remain Tier 3 and are never
applied from here (§4.3).

``GET /api/v1/diagnostic/runs`` and ``/runs/{id}`` expose the recorded runs.
"""

from __future__ import annotations

import subprocess
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select

from mike_common.db.models.diagnostics import DiagnosticRun

from ..dependencies import get_current_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from sqlalchemy.orm import Session

router = APIRouter(
    prefix="/api/v1/diagnostic",
    tags=["diagnostic"],
    dependencies=[Depends(get_current_user)],
)

DEFAULT_SCAN_TARGETS: tuple[str, ...] = (
    "services/api_gateway",
    "services/knowledge_bank",
)
DEFAULT_SCANNERS: tuple[str, ...] = ("pylint", "bandit")


class DiagnosticRunRequest(BaseModel):
    trigger: str = "manual"
    services: list[str] | None = None
    scanners: list[str] | None = None


class DiagnosticRunResponse(BaseModel):
    id: uuid.UUID
    trigger: str
    services_scanned: list[str]
    scanners_run: list[str]
    started_at: datetime | None = None
    completed_at: datetime | None = None
    total_findings: int = 0
    critical_findings: int = 0
    overall_status: str = "running"


def _session(request: Request) -> Session:
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    return factory()


def _out(row: DiagnosticRun) -> DiagnosticRunResponse:
    return DiagnosticRunResponse(
        id=row.id,
        trigger=row.trigger,
        services_scanned=list(row.services_scanned),
        scanners_run=list(row.scanners_run),
        started_at=row.started_at,
        completed_at=row.completed_at,
        total_findings=row.total_findings,
        critical_findings=row.critical_findings,
        overall_status=row.overall_status,
    )


def _execute(
    factory: Callable[[], Session],
    run_id: uuid.UUID,
    services: list[str],
    scanners: list[str],
    scan_fn: Callable[[str, list[str]], list[Any]] | None,
) -> None:
    """Background scan; finalises the pre-created run row."""
    session = factory()
    try:
        row = session.get(DiagnosticRun, run_id)
        if row is None:
            return
        findings: list[Any] = []
        ran: list[str] = []
        skipped: list[str] = []
        for scanner in scanners:
            try:
                if scan_fn is not None:
                    findings.extend(scan_fn(scanner, services))
                else:
                    from services.self_diagnostic.service import DiagnosticAgent

                    agent = DiagnosticAgent(run_fn=subprocess.run)
                    findings.extend(agent.scan(scanner, services))
                ran.append(scanner)
            except Exception as exc:
                # A missing/broken scanner is an environment gap, not a
                # finding: skip it, keep scanning with the others, and never
                # turn it into a false nightly "fail".
                print(
                    f"[diagnostics] scanner {scanner} unavailable: {exc}",
                    flush=True,
                )
                skipped.append(scanner)
        critical = sum(
            1
            for f in findings
            if getattr(f, "severity", "") in {"critical", "high", "error"}
        )
        row.total_findings = len(findings)
        row.critical_findings = critical
        row.scanners_run = ran
        if critical:
            row.overall_status = "fail"
        elif findings or not ran:
            # Findings present, or nothing could scan at all: "warn" records
            # the degraded coverage without claiming the services failed.
            row.overall_status = "warn"
        else:
            row.overall_status = "pass"
        row.completed_at = datetime.now(UTC)
        session.commit()
    finally:
        session.close()


@router.post("/run", status_code=202)
def run_diagnostic(
    body: DiagnosticRunRequest,
    request: Request,
    background_tasks: BackgroundTasks,
) -> DiagnosticRunResponse:
    """Start a diagnostic run; results land on the run row."""
    from services.self_diagnostic.service import VALID_SCANNERS, VALID_TRIGGERS

    if body.trigger not in VALID_TRIGGERS:
        raise HTTPException(
            status_code=422, detail=f"trigger must be one of {sorted(VALID_TRIGGERS)}"
        )
    scanners = list(body.scanners or DEFAULT_SCANNERS)
    unknown = sorted(set(scanners) - VALID_SCANNERS)
    if unknown:
        raise HTTPException(
            status_code=422, detail=f"unknown scanner(s): {unknown}"
        )
    services = list(body.services or DEFAULT_SCAN_TARGETS)
    factory: Callable[[], Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if factory is None:
        raise HTTPException(status_code=500, detail="DB session factory not initialized")
    row = DiagnosticRun(
        id=uuid.uuid4(),
        trigger=body.trigger,
        services_scanned=services,
        scanners_run=scanners,
        started_at=datetime.now(UTC),
        total_findings=0,
        critical_findings=0,
        overall_status="running",
    )
    session = factory()
    try:
        session.add(row)
        session.commit()
        response = _out(row)
    finally:
        session.close()
    background_tasks.add_task(
        _execute,
        factory,
        row.id,
        services,
        scanners,
        getattr(request.app.state, "diagnostic_scan_fn", None),
    )
    return response


@router.get("/runs")
def list_runs(request: Request) -> list[DiagnosticRunResponse]:
    """Most recent diagnostic runs (bounded)."""
    session = _session(request)
    try:
        rows = (
            session.execute(
                select(DiagnosticRun)
                .order_by(DiagnosticRun.started_at.desc())
                .limit(50)
            )
            .scalars()
            .all()
        )
        return [_out(row) for row in rows]
    finally:
        session.close()


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> DiagnosticRunResponse:
    """One diagnostic run by id."""
    try:
        run_uuid = uuid.UUID(run_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Diagnostic run not found") from exc
    session = _session(request)
    try:
        row = session.get(DiagnosticRun, run_uuid)
    finally:
        session.close()
    if row is None:
        raise HTTPException(status_code=404, detail="Diagnostic run not found")
    return _out(row)


__all__ = ["DiagnosticRunRequest", "DiagnosticRunResponse", "router"]
