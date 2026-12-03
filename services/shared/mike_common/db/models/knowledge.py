"""Knowledge Bank tables: knowledge_domain, knowledge_item,
knowledge_relationship, knowledge_entity (ARCHITECTURE.md 2.7)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, StringArray


class KnowledgeDomain(UUIDPkMixin, TimestampMixin, Base):
    """``knowledge_domain`` — hierarchical domains (materialized path)."""

    __tablename__ = "knowledge_domain"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    path: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("knowledge_domain.id"), nullable=True
    )
    depth: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class KnowledgeItem(UUIDPkMixin, TimestampMixin, Base):
    """``knowledge_item`` — one Git-tracked KB artefact with staging lifecycle."""

    __tablename__ = "knowledge_item"
    __table_args__ = (
        Index("ix_kbitem_domain_type_status", "domain_id", "type", "status"),
        Index("ix_kbitem_last_accessed", "last_accessed_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    domain_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("knowledge_domain.id"), nullable=False
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    project: Mapped[str | None] = mapped_column(String(128), nullable=True)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    tags: Mapped[list[str]] = mapped_column(StringArray(), nullable=False, default=list)
    format: Mapped[str] = mapped_column(String(16), nullable=False)
    ocr_extracted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    chunk_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    malware_scanned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    malware_scan_result: Mapped[str | None] = mapped_column(String(16), nullable=True)
    git_commit_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("approval_request.id"), nullable=True
    )
    last_accessed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class KnowledgeRelationship(UUIDPkMixin, Base):
    """``knowledge_relationship`` — graph edges (Enhancement 6)."""

    __tablename__ = "knowledge_relationship"
    __table_args__ = (
        UniqueConstraint(
            "source_item_id",
            "target_item_id",
            "relationship_type",
            name="uq_krel_src_tgt_type",
        ),
    )

    source_item_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("knowledge_item.id"), nullable=False
    )
    target_item_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("knowledge_item.id"), nullable=False
    )
    relationship_type: Mapped[str] = mapped_column(String(32), nullable=False)
    weight: Mapped[float] = mapped_column(Double, nullable=False, default=1.0)
    confidence: Mapped[float | None] = mapped_column(Double, nullable=True)
    extracted_by: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class KnowledgeEntity(UUIDPkMixin, Base):
    """``knowledge_entity`` — graph nodes with optional Chroma vector ids."""

    __tablename__ = "knowledge_entity"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "name", "entity_type", name="uq_kentity_user_name_type"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    vector_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class KbCurationRun(UUIDPkMixin, Base):
    """``kb_curation_run`` — one Knowledge Curator run report (P7-T03).

    Kept for every run, including clean ones (the spec forbids empty batches
    but requires a clean-run audit trail). ``report_json`` holds the four
    detector lists; ``batches_json`` the created approval batch ids.
    """

    __tablename__ = "kb_curation_run"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    duplicates_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    stale_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    orphans_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    gaps_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    report_json: Mapped[str] = mapped_column(Text, nullable=False)
    batches_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]", server_default="[]"
    )
    summary_md: Mapped[str] = mapped_column(Text, nullable=False)


__all__ = [
    "KbCurationRun",
    "KnowledgeDomain",
    "KnowledgeEntity",
    "KnowledgeItem",
    "KnowledgeRelationship",
]
