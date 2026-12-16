"""Knowledge Bank container API (P4-T02, §3.3 + §4.6).

FastAPI surface the API Gateway talks to over knowledge-net with HMAC
service tokens (§4.1: internal APIs are never exposed via Caddy):

  POST /internal/kb/stage      → one-time staging token + SHA-256 (§4.6 step 3)
  POST /internal/kb/finalize   → §4.6 steps 5-8 (token consume → git commit →
                                 Chroma index → knowledge_item row)
  POST /internal/kb/search     → semantic retrieval with §4.4-L5 metadata
  GET  /healthz                → liveness for the compose healthcheck

Dependencies are injected by services.runtime so containers wire real
PostgreSQL/Chroma while tests can build the app against SQLite + embedded
Chroma without any secrets.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from services.knowledge_bank.staging import KBStageManager

if TYPE_CHECKING:

    from collections.abc import Callable


@dataclass
class KBApiDeps:
    """Injected dependencies for the KB container API."""

    session_factory: Any
    engine: Any
    collection: Any
    kb_root: Any
    archive_root: Any
    staging_root: Any
    minter: Any

    @classmethod
    def from_runtime(
        cls,
        *,
        session_factory: Any,
        secret_reader: Callable[[str], str],
    ) -> KBApiDeps:
        """Container wiring: PostgreSQL engine + Chroma server + §4.8 secrets."""
        import os
        from pathlib import Path

        import chromadb

        from mike_common.security.service_tokens import ServiceTokenMinter
        from services.knowledge_bank.curator import CHROMA_COLLECTION_NAME
        from services.runtime import _build_engine

        engine = _build_engine()
        # §1.2: Chroma is its own container on knowledge-net; the KB service
        # reaches it over the HTTP client (never a shared volume path).
        host = os.environ.get("MIKE_CHROMA_HOST", "chroma")
        port = int(os.environ.get("MIKE_CHROMA_PORT", "8000"))
        client = chromadb.HttpClient(host=host, port=port)
        collection = client.get_or_create_collection(CHROMA_COLLECTION_NAME)
        return cls(
            session_factory=session_factory,
            engine=engine,
            collection=collection,
            kb_root=Path(os.environ.get("MIKE_KB_ROOT", "/kb")),
            archive_root=Path(os.environ.get("MIKE_KB_ARCHIVE_ROOT", "/archive")),
            staging_root=Path(os.environ.get("MIKE_KB_STAGING_ROOT", "/staging")),
            minter=ServiceTokenMinter(secret=secret_reader("internal_service_hmac_key")),
        )


class StageRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=512)
    content_b64: str = Field(min_length=1)
    domain_path: str = ""
    title: str = Field(min_length=1, max_length=512)
    user_id: str


class StageResponse(BaseModel):
    approval_id: str
    staging_token: str
    file_hash: str
    expires_in_s: int


class FinalizeRequest(BaseModel):
    approval_id: str
    approval_token: str
    filename: str
    content_b64: str = Field(min_length=1)
    domain_path: str = ""
    title: str
    user_id: str
    operation: str = "add"


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2048)
    k: int = Field(default=5, ge=1, le=50)
    domain_path: str | None = None


def _verify_service_token(
    minter: Any,
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
    x_service_sender: str | None = Header(default=None, alias="X-Service-Sender"),
    x_service_audience: str | None = Header(default=None, alias="X-Service-Audience"),
) -> str:
    """§4.1: HMAC service token; the sender is authorized to call KB."""
    if not x_service_token or not x_service_sender or not x_service_audience:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="service token required"
        )
    try:
        # Positional on purpose: ServiceTokenMinter.verify(token, expected_sender,
        # expected_audience) — kwargs-style calls TypeError on the real minter
        # and were being swallowed as 401s (caught by the P5-T02 offline drill).
        minter.verify(x_service_token, x_service_sender, x_service_audience)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid service token"
        ) from exc
    return x_service_sender


def create_app(*, deps: KBApiDeps) -> FastAPI:
    app = FastAPI(title="M.I.K.E. Knowledge Bank", version="1.0.0")

    def require_token(
        token: str | None = Header(default=None, alias="X-Service-Token"),
        sender: str | None = Header(default=None, alias="X-Service-Sender"),
        audience: str | None = Header(default=None, alias="X-Service-Audience"),
    ) -> str:
        return _verify_service_token(deps.minter, token, sender, audience)

    @app.post(
        "/internal/kb/stage",
        response_model=StageResponse,
        dependencies=[Depends(require_token)],
    )
    def stage(body: StageRequest) -> StageResponse:
        import base64
        import secrets as _secrets
        import uuid as _uuid

        manager = KBStageManager(staging_root=deps.staging_root)
        try:
            content = base64.b64decode(body.content_b64, validate=True)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="content_b64 is not valid base64",
            ) from exc
        try:
            staged = manager.stage(content, original_filename=body.filename)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc

        approval_id = str(_uuid.uuid4())
        staging_token = _secrets.token_urlsafe(32)
        return StageResponse(
            approval_id=approval_id,
            staging_token=staging_token,
            file_hash=staged.file_hash,
            expires_in_s=3600,
        )

    @app.post(
        "/internal/kb/finalize",
        dependencies=[Depends(require_token)],
    )
    def finalize(body: FinalizeRequest) -> dict[str, Any]:
        import base64

        from services.knowledge_bank.finalize import FinalizeError, finalize_kb_item

        try:
            content = base64.b64decode(body.content_b64, validate=True)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="content_b64 is not valid base64",
            ) from exc
        try:
            result = finalize_kb_item(
                engine=deps.engine,
                approval_id=body.approval_id,
                approval_token=body.approval_token,
                kb_root=deps.kb_root,
                archive_root=deps.archive_root,
                collection=deps.collection,
                content=content,
                filename=body.filename,
                domain_path=body.domain_path,
                title=body.title,
                user_id=body.user_id,
                operation=body.operation,
            )
        except FinalizeError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        return {
            "item_id": result.item_id,
            "path": result.path,
            "git_commit_hash": result.git_commit_hash,
            "chunk_count": result.chunk_count,
        }

    @app.post(
        "/internal/kb/search",
        dependencies=[Depends(require_token)],
    )
    def search(body: SearchRequest) -> dict[str, Any]:
        from services.knowledge_bank.finalize import semantic_search

        hits = semantic_search(
            deps.collection, query=body.query, k=body.k, domain_path=body.domain_path
        )
        return {"hits": hits}

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "service": "knowledge_bank"}

    return app


__all__ = ["KBApiDeps", "create_app"]
