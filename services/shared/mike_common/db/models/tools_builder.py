"""Tools registry & builder tables: registered_tool, builder_job, tool_function
(ARCHITECTURE.md 2.8, function calling = Enhancement 5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class RegisteredTool(UUIDPkMixin, TimestampMixin, Base):
    """``registered_tool`` — deployed user-built tool with exposure metadata."""

    __tablename__ = "registered_tool"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    project_slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    repository_url: Mapped[str] = mapped_column(String(512), nullable=False)
    container_name: Mapped[str] = mapped_column(String(128), nullable=False)
    image_tag: Mapped[str | None] = mapped_column(String(255), nullable=True)
    internal_port: Mapped[int | None] = mapped_column(nullable=True)
    public_url_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    network: Mapped[str] = mapped_column(String(16), nullable=False, default="backend")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="building")
    version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    deploy_approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    risk_exposure: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    volumes_mounted: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONText(), nullable=False, default=list
    )
    ports_exposed: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONText(), nullable=False, default=list
    )
    internet_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class BuilderJob(UUIDPkMixin, Base):
    """``builder_job`` — natural-language build request lifecycle in sandbox."""

    __tablename__ = "builder_job"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    tool_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("registered_tool.id"), nullable=True
    )
    command_text: Mapped[str] = mapped_column(Text, nullable=False)
    project_name: Mapped[str] = mapped_column(String(64), nullable=False)
    staging_dir: Mapped[str] = mapped_column(String(512), nullable=False)
    risk_score: Mapped[float] = mapped_column(Double, nullable=False)
    urgency_score: Mapped[float] = mapped_column(Double, nullable=False)
    scope_score: Mapped[float] = mapped_column(Double, nullable=False)
    scope_breakdown: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    tests_passed: Mapped[bool | None] = mapped_column(nullable=True)
    lint_passed: Mapped[bool | None] = mapped_column(nullable=True)
    build_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    diff_manifest: Mapped[dict[str, Any] | None] = mapped_column(
        JSONText(), nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ToolFunction(UUIDPkMixin, Base):
    """``tool_function`` — function-calling registry entry (Enhancement 5)."""

    __tablename__ = "tool_function"
    __table_args__ = (
        UniqueConstraint("tool_id", "name", name="uq_tool_function_tool_name"),
    )

    tool_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("registered_tool.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    parameters_schema: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(512), nullable=False)
    auth_token_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_state_changing: Mapped[bool] = mapped_column(Boolean, nullable=False)
    min_approval_tier: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


__all__ = ["BuilderJob", "RegisteredTool", "ToolFunction"]
