"""§3.16 Self-Diagnostic & Patches API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from datetime import datetime  # noqa: TC003 - required at runtime by pydantic
from typing import Literal

from pydantic import BaseModel, Field

__all__ = [
    "DiagnosticRunRequest",
    "DiagnosticRunResponse",
    "PatchApproveRequest",
    "PatchResponse",
]


class DiagnosticRunRequest(BaseModel):
    trigger: Literal["manual", "scheduled", "alert"] = "manual"
    services: list[str] | None = None  # None → all services
    scanners: list[Literal["pylint", "bandit", "trivy", "integration"]] | None = None


class DiagnosticRunResponse(BaseModel):
    id: uuid.UUID
    trigger: str
    services_scanned: list[str]
    scanners_run: list[str]
    started_at: datetime | None = None
    completed_at: datetime | None = None
    total_findings: int = 0
    critical_findings: int = 0
    overall_status: Literal["running", "pass", "warn", "fail"] = "running"
    report_artifact_path: str | None = None


class PatchResponse(BaseModel):
    id: uuid.UUID
    target_service: str
    patch_type: Literal["bugfix", "security", "perf", "refactor"]
    severity: Literal["low", "medium", "high", "critical"]
    detected_by: str
    apply_status: Literal["proposed", "applying", "applied", "failed", "reverted"]
    approval_id: uuid.UUID | None = None
    applied_at: datetime | None = None
    diff_summary: str | None = None


class PatchApproveRequest(BaseModel):
    """§3.16 approve endpoint body; apply is Tier 3 (MFA + cooldown, §4.3)."""

    totp_code: str | None = Field(default=None, min_length=6, max_length=6)
    comment: str | None = None
