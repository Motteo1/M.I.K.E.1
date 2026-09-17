"""§3.3 Knowledge Management API schemas.

Declares the public API contract for propose/upload/search flows
(ARCHITECTURE.md §3.3).  Domain-level models remain in ``models.py``; this
module is the wire contract used by the API Gateway KB endpoints.
"""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from datetime import datetime  # noqa: TC003 - required at runtime by pydantic
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "KnowledgeItemResponse",
    "KnowledgeMetadata",
    "KnowledgeProposeRequest",
    "KnowledgeSearchResult",
    "KnowledgeUploadResponse",
]


class KnowledgeMetadata(BaseModel):
    """§3.3 metadata block attached to every propose/upload."""

    project: str | None = None
    tags: list[str] = Field(default_factory=list)
    type: str | None = None
    source: str = "manual"


class KnowledgeProposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation: Literal["add", "update", "delete"]
    domain_path: str | None = None  # auto-suggest via DomainRouter
    path: str | None = None  # relative within KB
    title: str = Field(min_length=1, max_length=512)
    content: str | None = None  # Markdown body; None for delete
    metadata: KnowledgeMetadata
    proposed_type: str | None = None  # auto-classified if omitted

    @model_validator(mode="after")
    def _delete_cannot_carry_content(self) -> KnowledgeProposeRequest:
        if self.operation == "delete" and self.content is not None:
            raise ValueError("delete proposals must not carry content")
        return self


class KnowledgeUploadResponse(BaseModel):
    staging_id: uuid.UUID
    approval_id: uuid.UUID
    extracted_text_preview: str
    domain_suggestions: list[tuple[str, float]]
    file_metadata: dict[str, object]


class KnowledgeItemResponse(BaseModel):
    id: uuid.UUID
    domain_path: str
    title: str
    type: str
    tags: list[str]
    status: str
    last_accessed_at: datetime | None = None
    git_commit: str | None = None
    chunk_count: int = 0


class KnowledgeSearchResult(BaseModel):
    chunk_id: str
    item_id: uuid.UUID
    title: str
    path: str
    domain_path: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    snippet: str
    matched_entities: list[str] = Field(default_factory=list)
