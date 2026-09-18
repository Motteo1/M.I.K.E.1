"""Auth router: register, login, refresh, TOTP verify."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from mike_common.db import Base
from mike_common.security.jwt_manager import JWTManager, TokenPair
from mike_common.security.passwords import hash_password, verify_password
from mike_common.security.totp import TotpManager, generate_provisioning_uri

router = APIRouter(prefix="/auth", tags=["auth"])


# ── Request/Response Models ─────────────────────────────────────────────────


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=16)


class LoginRequest(BaseModel):
    username: str
    password: str
    totp_code: str | None = Field(None, min_length=6, max_length=6)


class RefreshRequest(BaseModel):
    refresh_token: str


class TotpVerifyRequest(BaseModel):
    totp_code: str = Field(min_length=6, max_length=6)
    mfa_action: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = 900
    requires_totp_setup: bool = False
    totp_provisioning_uri: str | None = None


# ── Helpers ─────────────────────────────────────────────────────────────────


def _get_jwt_manager(request: Request) -> JWTManager:
    mgr: JWTManager | None = getattr(request.app.state, "jwt_manager", None)
    if mgr is None:
        raise RuntimeError("JWT manager not initialized on app.state")
    return mgr


def _get_session_factory(request: Request) -> Any:
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise RuntimeError("DB session factory not initialized")
    return factory


def _issue_tokens(
    jwt_mgr: JWTManager,
    user_id: str,
    role: str,
    request: Request,
) -> TokenPair:
    """Issue access + refresh token pair."""
    ip = request.client.host if request.client else "unknown"
    ua = request.headers.get("user-agent", "unknown")
    access_token = jwt_mgr.issue_access(sub=user_id, role=role)
    pair = jwt_mgr.issue_refresh(user_id=user_id, ip_address=ip, user_agent=ua)
    # Return access_ttl (900s) as expires_in, not refresh TTL
    return TokenPair(access=access_token, token=pair.token, expires_in=900)


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.post("/register", response_model=TokenResponse)
def register(
    body: RegisterRequest,
    request: Request,
) -> TokenResponse:
    jwt_mgr = _get_jwt_manager(request)
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        # Check duplicate username
        user_table = Base.metadata.tables.get("user")
        if user_table is not None:
            existing = session.execute(
                user_table.select().where(user_table.c.username == body.username)
            ).fetchone()
            if existing:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username taken")

        user_id = str(uuid.uuid4())
        pw_hash = hash_password(body.password)

        if user_table is not None:
            session.execute(
                user_table.insert().values(
                    id=uuid.UUID(user_id),
                    username=body.username,
                    password_hash=pw_hash,
                    totp_enabled=False,
                    role="user",
                )
            )
            session.commit()

        pair = _issue_tokens(jwt_mgr, user_id, "user", request)
        return TokenResponse(
            access_token=pair.access,
            refresh_token=pair.token,
            expires_in=pair.expires_in,
        )
    finally:
        session.close()


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request) -> TokenResponse:
    jwt_mgr = _get_jwt_manager(request)
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        user_table = Base.metadata.tables.get("user")
        if user_table is None:
            raise HTTPException(status_code=500, detail="User table not found")

        row = session.execute(
            user_table.select().where(user_table.c.username == body.username)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

        # Verify password
        if not verify_password(body.password, row.password_hash):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

        user_id = str(row.id)
        role = row.role

        # Check TOTP if enabled
        totp_enabled = row.totp_enabled
        if totp_enabled:
            if not body.totp_code:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="TOTP code required",
                    headers={"X-Requires-Totp": "true"},
                )
            totp_secret = row.totp_secret
            mgr = TotpManager()
            if not mgr.verify(totp_secret, body.totp_code):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid TOTP code")

        pair = _issue_tokens(jwt_mgr, user_id, role, request)
        return TokenResponse(
            access_token=pair.access,
            refresh_token=pair.token,
            expires_in=pair.expires_in,
        )
    finally:
        session.close()


@router.post("/refresh", response_model=TokenResponse)
def refresh(body: RefreshRequest, request: Request) -> TokenResponse:
    jwt_mgr = _get_jwt_manager(request)
    ip = request.client.host if request.client else "unknown"
    ua = request.headers.get("user-agent", "unknown")

    try:
        claims = jwt_mgr.verify_refresh(body.refresh_token, ip_address=ip, user_agent=ua)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from exc

    # Issue new pair
    access_token = jwt_mgr.issue_access(sub=claims.sub, role="user")
    new_pair = jwt_mgr.issue_refresh(user_id=claims.sub, ip_address=ip, user_agent=ua)
    return TokenResponse(
        access_token=access_token,
        refresh_token=new_pair.token,
        expires_in=new_pair.expires_in,
    )


@router.post("/totp/setup")
def totp_setup(request: Request) -> dict[str, str]:
    """Generate TOTP secret and provisioning URI for user setup."""
    mgr = TotpManager(account_name="mike@local", issuer="Project Mike")
    secret = mgr.generate_secret()
    uri = generate_provisioning_uri(secret, "mike@local")
    return {"secret": secret, "provisioning_uri": uri}
