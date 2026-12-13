"""FastAPI dependencies: DB session, JWT auth, automation auth, current user."""

from __future__ import annotations

import hmac
import re
from typing import TYPE_CHECKING, Annotated

import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from mike_common.security.jwt_manager import JWTManager

# Module-level defaults replaced at startup via create_app
_jwt_manager: JWTManager | None = None
_db_session_factory: Callable[[], Session] | None = None
_automation_token: str | None = None

# §4.3: n8n is the API (automation) channel. Its token authenticates exactly
# the calls the baked workflows make — never the human-only actions (approve,
# reject, batch decisions, apply-suggestions, patch/tool/log-level changes) and
# never an endpoint outside this list. Paths are FastAPI route templates; the
# allowlist is asserted against the mounted app in the gateway tests.
AUTOMATION_HEADER = "X-Mike-Automation"
AUTOMATION_ALLOWLIST: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/v1/notifications"),
        ("GET", "/api/v1/conversations"),
        ("POST", "/api/v1/agent/plan"),
        ("POST", "/api/v1/builder/request"),
        ("GET", "/api/v1/builder/jobs"),
        ("GET", "/api/v1/builder/jobs/{job_id}"),
        ("GET", "/api/v1/news"),
        ("GET", "/api/v1/interests"),
        ("GET", "/api/v1/calendar/events"),
        ("POST", "/api/v1/conversations/{conversation_id}/summarize"),
        ("POST", "/api/v1/code-review/run"),
        ("POST", "/api/v1/diagnostic/run"),
        ("GET", "/api/v1/tasks"),
        ("POST", "/api/v1/triage/run"),
        ("POST", "/api/v1/knowledge/curate"),
        ("POST", "/api/v1/meetings/prep/run"),
        ("POST", "/api/v1/reflection/run"),
        ("POST", "/api/v1/diagnostic/red-team/run"),
        ("POST", "/api/v1/weekly-review/run"),
    }
)


def set_dependencies(jwt_manager: JWTManager, db_session_factory: Callable[[], Session]) -> None:
    global _jwt_manager, _db_session_factory
    _jwt_manager = jwt_manager
    _db_session_factory = db_session_factory


def set_automation_token(token: str | None) -> None:
    """Configure the n8n automation token (None disables the channel)."""
    global _automation_token
    _automation_token = token or None


def get_db() -> Generator[Session, None, None]:
    if _db_session_factory is None:
        raise RuntimeError("DB session factory not configured")
    session = _db_session_factory()
    try:
        yield session
    finally:
        session.close()


def _compile_route(template: str) -> re.Pattern[str]:
    """Compile a FastAPI path template (``/jobs/{id}``) into a matcher."""
    parts = re.split(r"(\{[^/}]+\})", template)
    return re.compile(
        "".join("[^/]+" if part.startswith("{") else re.escape(part) for part in parts)
    )


_AUTOMATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (method, _compile_route(template))
    for method, template in sorted(AUTOMATION_ALLOWLIST)
)


def _automation_route_allowed(method: str, path: str) -> bool:
    return any(
        method == verb and pattern.fullmatch(path)
        for verb, pattern in _AUTOMATION_PATTERNS
    )


def _automation_principal() -> dict[str, str]:
    """Resolve the instance owner (the single admin account) for automation.

    Single-user installs bootstrap exactly one admin (``auth.register``); the
    automation channel acts as that Principal so scheduled digests, preps and
    reviews land in the owner's own data. Fail closed when no admin exists.
    """
    from sqlalchemy import select

    from mike_common.db import Base

    if _db_session_factory is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="DB session factory not configured",
        )
    session = _db_session_factory()
    try:
        table = Base.metadata.tables.get("user")
        if table is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="User table not registered",
            )
        row = session.execute(
            select(table.c.id, table.c.role)
            .where(table.c.role == "admin")
            .order_by(table.c.created_at)
            .limit(1)
        ).fetchone()
    finally:
        session.close()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No admin account is available for automation",
        )
    return {"sub": str(row.id), "role": str(row.role), "token_id": "automation"}


def _verify_automation(provided: str, method: str, path: str) -> dict[str, str]:
    """Verify the automation header (constant-time) and scope it to the allowlist."""
    if not _automation_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Automation token is not configured",
        )
    try:
        matches = hmac.compare_digest(provided, _automation_token)
    except TypeError:  # non-ASCII header value
        matches = False
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid automation token",
        )
    if not _automation_route_allowed(method, path):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Automation token is not permitted on this route",
        )
    return _automation_principal()


def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    x_mike_automation: str | None = Header(default=None),
) -> dict[str, str]:
    """Authenticate the caller: automation header first, then JWT bearer."""
    if x_mike_automation is not None:
        return _verify_automation(x_mike_automation, request.method, request.url.path)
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
