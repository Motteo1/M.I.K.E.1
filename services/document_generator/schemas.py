"""§3.12 Document Generation (Enhancement 7) API schemas."""

from __future__ import annotations

import uuid  # noqa: TC003 - required at runtime by pydantic
from typing import Any, Literal

from pydantic import BaseModel, Field

__all__ = ["DocumentGenerateRequest"]


class DocumentGenerateRequest(BaseModel):
    template_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=512)
    output_format: Literal["pdf", "docx", "pptx", "html", "md"]
    input_data: dict[str, Any]
    save_to_knowledge: bool = False
    knowledge_domain: str | None = None
