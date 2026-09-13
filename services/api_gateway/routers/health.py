"""Health endpoint router."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health_check() -> dict[str, str]:
    """Liveness probe — returns healthy status."""
    return {"status": "healthy", "service": "api-gateway"}
