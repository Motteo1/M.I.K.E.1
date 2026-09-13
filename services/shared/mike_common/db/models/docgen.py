"""Document generation tables: document_template, generated_document
(ARCHITECTURE.md 2.14, Enhancement 7)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class DocumentTemplate(UUIDPkMixin, TimestampMixin, Base):
    """``document_template`` — Jinja2/PPTX template with variable schema."""

    __tablename__ = "document_template"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_format: Mapped[str] = mapped_column(String(8), nullable=False)
    template_content: Mapped[str] = mapped_column(Text, nullable=False)
    variables_schema: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    example_data: Mapped[dict[str, Any] | None] = mapped_column(JSONText(), nullable=True)
    approval_tier_override: Mapped[int | None] = mapped_column(
        SmallInteger, nullable=True
    )


class GeneratedDocument(UUIDPkMixin, Base):
    """``generated_document`` — rendered artefact with KB save linkage."""

    __tablename__ = "generated_document"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    template_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("document_template.id"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    output_format: Mapped[str] = mapped_column(String(8), nullable=False)
    input_data: Mapped[dict[str, Any]] = mapped_column(JSONText(), nullable=False)
    output_path: Mapped[str] = mapped_column(String(512), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    saved_to_knowledge_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("knowledge_item.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default="now()"
    )


__all__ = ["DocumentTemplate", "GeneratedDocument"]
