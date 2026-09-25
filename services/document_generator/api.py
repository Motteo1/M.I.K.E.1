"""Document Generator container API (P4-T02, §3.12).

FastAPI surface for template-registered document rendering (DOCX/PPTX/PDF/HTML
per §2.14). Internal service — HMAC service tokens, backend network only.

  POST /internal/docgen/templates    → register a Jinja2 template (§3.12)
  POST /internal/docgen/generate     → render a document (format validated)
  GET  /healthz                      → liveness for the compose healthcheck

Dependencies are injected by services.runtime so containers wire the real
TemplateRegistry + DocumentGenerator while tests inject fakes without secrets.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

if TYPE_CHECKING:

    import uuid
    from collections.abc import Callable

    from services.document_generator.service import GeneratedDocument


class _RegistryLike(Protocol):
    """Structural conformance with TemplateRegistry.create."""

    def create(
        self,
        *,
        user_id: uuid.UUID,
        name: str,
        output_format: str,
        template_content: str,
        variables_schema: dict[str, str] | None = ...,
        example_data: dict[str, Any] | None = ...,
        approval_tier_override: int | None = ...,
    ) -> Any: ...


class _GeneratorLike(Protocol):
    """Structural conformance with DocumentGenerator.generate."""

    def generate(
        self,
        *,
        user_id: uuid.UUID,
        title: str,
        output_format: str,
        input_data: dict[str, Any],
        template_id: uuid.UUID | None = ...,
        approval_id: uuid.UUID | None = ...,
        save_to_knowledge: bool = ...,
        knowledge_domain: str | None = ...,
    ) -> GeneratedDocument: ...


@dataclass
class DocGenApiDeps:
    """Injected dependencies for the document-generator container API."""

    registry: _RegistryLike
    generator: _GeneratorLike
    minter: Any

    @classmethod
    def from_runtime(
        cls, *, secret_reader: Callable[[str], str]
    ) -> DocGenApiDeps:
        """Container wiring: real registry + generator + §4.8 secret."""
        from mike_common.security.service_tokens import ServiceTokenMinter
        from services.document_generator.service import (
            DocumentGenerator,
            TemplateRegistry,
        )

        registry = TemplateRegistry()
        generator = DocumentGenerator(
            registry=registry,
            output_dir=os.path.join(tempfile.gettempdir(), "docgen-out"),
        )
        return cls(
            registry=registry,
            generator=generator,
            minter=ServiceTokenMinter(
                secret=secret_reader("internal_service_hmac_key")
            ),
        )


class TemplateRegisterRequest(BaseModel):
    user_id: str
    name: str = Field(min_length=1, max_length=256)
    template: str = Field(min_length=1, max_length=1_000_000)
    format: str = Field(default="html")


class GenerateRequest(BaseModel):
    user_id: str
    template_id: str
    title: str = Field(min_length=1, max_length=512)
    format: str
    input_data: dict[str, Any] = Field(default_factory=dict)


def _verify_service_token(
    minter: Any,
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
    x_service_sender: str | None = Header(default=None, alias="X-Service-Sender"),
    x_service_audience: str | None = Header(default=None, alias="X-Service-Audience"),
) -> str:
    """§4.1: HMAC service token check (sender/audience scoped)."""
    if not x_service_token or not x_service_sender or not x_service_audience:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="service token required"
        )
    try:
        minter.verify(
            token=x_service_token, sender=x_service_sender, audience=x_service_audience
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid service token"
        ) from exc
    return x_service_sender


def create_app(*, deps: DocGenApiDeps) -> FastAPI:
    app = FastAPI(title="M.I.K.E. Document Generator", version="1.0.0")

    def require_token(
        token: str | None = Header(default=None, alias="X-Service-Token"),
        sender: str | None = Header(default=None, alias="X-Service-Sender"),
        audience: str | None = Header(default=None, alias="X-Service-Audience"),
    ) -> str:
        return _verify_service_token(deps.minter, token, sender, audience)

    @app.post(
        "/internal/docgen/templates",
        dependencies=[Depends(require_token)],
    )
    def register(body: TemplateRegisterRequest) -> dict[str, str]:
        import uuid as _uuid

        try:
            template = deps.registry.create(
                user_id=_uuid.UUID(body.user_id),
                name=body.name,
                output_format=body.format,
                template_content=body.template,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        return {"status": "registered", "template_id": str(template.id)}

    @app.post("/internal/docgen/generate", dependencies=[Depends(require_token)])
    def generate(body: GenerateRequest) -> dict[str, str]:
        import uuid as _uuid

        try:
            doc = deps.generator.generate(
                user_id=_uuid.UUID(body.user_id),
                title=body.title,
                output_format=body.format,
                input_data=body.input_data,
                template_id=_uuid.UUID(body.template_id),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        return {"status": "generated", "output": str(doc.output_path)}

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "document_generator"}

    return app


__all__ = ["DocGenApiDeps", "create_app"]
