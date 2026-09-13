"""Self-diagnostic & self-healing tables: system_patch, diagnostic_run
(ARCHITECTURE.md 2.12)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, UUIDPkMixin
from mike_common.db.types import GUID, JSONText, StringArray


class SystemPatch(UUIDPkMixin, Base):
    """``system_patch`` — scanner-found fix with Tier 3 approval pipeline."""

    __tablename__ = "system_patch"

    target_service: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    git_repo: Mapped[str] = mapped_column(String(512), nullable=False)
    branch: Mapped[str] = mapped_column(String(64), nullable=False, default="main")
    patch_type: Mapped[str] = mapped_column(String(16), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    detected_by: Mapped[str] = mapped_column(String(64), nullable=False)
    findings_json: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    diff_text: Mapped[str] = mapped_column(Text, nullable=False)
    test_result: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    apply_status: Mapped[str] = mapped_column(String(16), nullable=False, default="proposed")
    rollback_commit: Mapped[str | None] = mapped_column(String(64), nullable=True)


class DiagnosticRun(UUIDPkMixin, Base):
    """``diagnostic_run`` — one scheduled/manual scan across services."""

    __tablename__ = "diagnostic_run"

    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    services_scanned: Mapped[list[str]] = mapped_column(StringArray(), nullable=False)
    scanners_run: Mapped[list[str]] = mapped_column(StringArray(), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    total_findings: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    critical_findings: Mapped[int] = mapped_column(
        nullable=False, default=0, server_default="0"
    )
    report_artifact_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    overall_status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")


__all__ = ["SystemPatch", "DiagnosticRun"]
