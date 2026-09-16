"""Pydantic models for the Knowledge Bank Service.

Mirrors the SQLAlchemy tables in ARCHITECTURE.md §2.7:
  - knowledge_domain
  - knowledge_item
  - knowledge_relationship
  - knowledge_entity

These are the API/request models used by the KB endpoints.
"""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator

# ── Enums ──────────────────────────────────────────────────────────────────────


class KnowledgeItemType(StrEnum):
    """Allowed values for knowledge_item.type (ARCHITECTURE.md §2.7)."""

    NOTE = "note"
    MEETING = "meeting"
    IDEA = "idea"
    DECISION = "decision"
    REFERENCE = "reference"
    AUTO_DISCOVERED = "auto_discovered"
    UPLOADED_PDF = "uploaded_pdf"
    UPLOADED_DOCX = "uploaded_docx"
    CONVERSATION_SUMMARY = "conversation_summary"
    CODE_REVIEW = "code_review"
    OTHER = "other"


class KnowledgeSource(StrEnum):
    """Allowed values for knowledge_item.source."""

    MANUAL = "manual"
    UPLOADED = "uploaded"
    AUTO_DISCOVERED = "auto_discovered"
    CONVERSATION = "conversation"
    NEWS = "news"
    EXTERNAL = "external"


class KnowledgeFormat(StrEnum):
    """Allowed values for knowledge_item.format."""

    MD = "md"
    TXT = "txt"
    PDF = "pdf"
    DOCX = "docx"
    PNG = "png"
    JPG = "jpg"
    MP3 = "mp3"
    OTHER = "other"


class KnowledgeItemStatus(StrEnum):
    """Allowed values for knowledge_item.status."""

    ACTIVE = "active"
    ARCHIVED = "archived"
    STAGED = "staged"


# ── Domain models ─────────────────────────────────────────────────────────────


class KnowledgeDomainBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str | None = None
    parent_id: uuid.UUID | None = None
    is_system: bool = False


class KnowledgeDomain(KnowledgeDomainBase):
    id: uuid.UUID
    path: str  # materialized path, e.g. "1.3.7."
    depth: int = 0
    created_at: str | None = None
    updated_at: str | None = None


class KnowledgeDomainCreate(KnowledgeDomainBase):
    pass


# ── Item models ───────────────────────────────────────────────────────────────


class KnowledgeItemBase(BaseModel):
    title: str = Field(min_length=1, max_length=512)
    project: str | None = None
    type: KnowledgeItemType
    tags: list[str] = Field(default_factory=list)
    format: KnowledgeFormat
    source: KnowledgeSource
    domain_id: uuid.UUID
    ocr_extracted: bool = False
    malware_scan_result: str | None = None


class KnowledgeItemCreate(KnowledgeItemBase):
    pass


class KnowledgeItem(KnowledgeItemBase):
    id: uuid.UUID
    user_id: uuid.UUID
    path: str  # relative path in KB volume
    file_hash: str  # SHA-256
    status: KnowledgeItemStatus
    chunk_count: int = 0
    malware_scanned: bool = False
    git_commit_hash: str | None = None
    approval_id: uuid.UUID | None = None
    created_at: str | None = None
    updated_at: str | None = None
    last_accessed_at: str | None = None

    @field_validator("tags")
    @classmethod
    def _tags_must_be_strings(cls, v: Any) -> list[str]:
        if not isinstance(v, list):
            raise ValueError("tags must be a list")
        return [str(t) for t in v]


class KnowledgeItemForPost(KnowledgeItemBase):
    """Used when we POST a new item (no id/status yet)."""

    file_hash: str = Field(min_length=1)
    size_bytes: int = Field(ge=0)
    original_filename: str = Field(min_length=1, max_length=512)
