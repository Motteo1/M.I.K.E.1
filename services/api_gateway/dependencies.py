"""FastAPI dependencies: DB session, JWT auth, current user extraction."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated

import jwt
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from mike_common.security.jwt_manager import JWTManager

# Module-level defaults replaced at startup via create_app
_jwt_manager: JWTManager | None = None
_db_session_factory: Callable[[], Session] | None = None


def set_dependencies(jwt_manager: JWTManager, db_session_factory: Callable[[], Session]) -> None:
    global _jwt_manager, _db_session_factory
    _jwt_manager = jwt_manager
    _db_session_factory = db_session_factory


def get_db() -> Generator[Session, None, None]:
    if _db_session_factory is None:
        raise RuntimeError("DB session factory not configured")
    session = _db_session_factory()
    try:
        yield session
    finally:
        session.close()


def get_current_user(authorization: str | None = Header(None)) -> dict[str, str]:
    """Extract and verify JWT from Authorization header. Returns claims dict."""
    if _jwt_manager is None:
        raise RuntimeError("JWT manager not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )
    token = authorization.removeprefix("Bearer ").strip()
    try:
        claims = _jwt_manager.verify_access(token)
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc
    return {"sub": claims.sub, "role": claims.role, "token_id": claims.token_id}


# Type aliases for FastAPI Depends
CurrentUser = Annotated[dict[str, str], Depends(get_current_user)]
DBSession = Annotated[Session, Depends(get_db)]
