"""Auth router: register, login, refresh, TOTP verify."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import jwt
from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from mike_common.db import Base
from mike_common.security.jwt_manager import JWTManager, TokenPair
from mike_common.security.passwords import hash_password, verify_password
from mike_common.security.totp import TotpManager, generate_provisioning_uri

from ..throttle import LoginThrottle
from .approvals import _audit

router = APIRouter(prefix="/auth", tags=["auth"])


# ── Request/Response Models ─────────────────────────────────────────────────


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=16)
    # Only honoured for an authenticated admin caller; self-registration always
    # creates a plain ``user``.
    role: Literal["user", "admin"] = "user"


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


def _get_login_throttle(request: Request) -> LoginThrottle:
    """Per-app LoginThrottle (P6-T05): one instance per FastAPI app, lazily bound."""
    throttle: LoginThrottle | None = getattr(request.app.state, "login_throttle", None)
    if throttle is None:
        throttle = LoginThrottle()
        request.app.state.login_throttle = throttle
    return throttle


def _registration_open() -> bool:
    """Whether self-service registration is enabled (``MIKE_ALLOW_REGISTRATION``).

    Closed by default: a fresh install bootstraps its owner through the first
    registration, after which only an admin can create accounts.
    """
    return os.environ.get("MIKE_ALLOW_REGISTRATION", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _caller_claims(jwt_mgr: JWTManager, authorization: str | None) -> Any | None:
    """Decode an optional bearer token for admin-only registration."""
    if not authorization:
        return None
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Authorization header"
        )
    try:
        return jwt_mgr.verify_access(authorization.removeprefix("Bearer ").strip())
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc


def _retry_after_seconds(locked_until: datetime | None) -> int:
    """Whole seconds until the lockout lifts (>= 1)."""
    if locked_until is None:
        return 60
    remaining = (locked_until - datetime.now(UTC)).total_seconds()
    return max(1, int(remaining) + 1)


def _record_failed_attempt(throttle: LoginThrottle, session: Any, username: str) -> None:
    """Count a failed login; audit the moment the threshold locks the username (§4.7)."""
    was_locked, _ = throttle.is_locked(username)
    throttle.record_failure(username)
    locked, _ = throttle.is_locked(username)
    if locked and not was_locked:
        _audit(
            session,
            actor=username,
            action="auth.lockout",
            target=username,
            result="denied",
            metadata={"reason": "brute-force lockout"},
        )


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.post("/register", response_model=TokenResponse)
def register(
    body: RegisterRequest,
    request: Request,
    authorization: str | None = Header(default=None),
) -> TokenResponse:
    """Create an account.

    Registration is closed by default (``MIKE_ALLOW_REGISTRATION``):

    - the **first** account on an empty database is always allowed and becomes
      the owner/admin (fresh-install bootstrap);
    - afterwards only an authenticated admin may register further accounts;
    - ``MIKE_ALLOW_REGISTRATION=true`` re-opens public sign-up (development).
    """
    jwt_mgr = _get_jwt_manager(request)
    session_factory = _get_session_factory(request)
    session = session_factory()
    try:
        user_table = Base.metadata.tables.get("user")
        if user_table is None:
            raise HTTPException(status_code=500, detail="User table not found")

        user_count = session.execute(select(func.count()).select_from(user_table)).scalar_one()
        first_user = user_count == 0
        caller = _caller_claims(jwt_mgr, authorization)
        caller_is_admin = caller is not None and caller.role == "admin"

        if not (first_user or caller_is_admin or _registration_open()):
            _audit(
                session,
                actor=body.username,
                action="auth.register",
                target=body.username,
                result="denied",
                metadata={"reason": "registration closed"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Registration is closed",
            )

        existing = session.execute(
            user_table.select().where(user_table.c.username == body.username)
        ).fetchone()
        if existing:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username taken")

        user_id = str(uuid.uuid4())
        pw_hash = hash_password(body.password)
        # Bootstrap and admin-created accounts may be admins; a public
        # self-registration never can be.
        role = "admin" if first_user or (caller_is_admin and body.role == "admin") else "user"

        session.execute(
            user_table.insert().values(
                id=uuid.UUID(user_id),
                username=body.username,
                password_hash=pw_hash,
                totp_enabled=False,
                role=role,
            )
        )
        session.commit()
        _audit(
            session,
            actor=body.username,
            action="auth.register",
            target=body.username,
            result="success",
            metadata={"role": role, "bootstrap": first_user},
        )

        pair = _issue_tokens(jwt_mgr, user_id, role, request)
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
    throttle = _get_login_throttle(request)
    session = session_factory()
    try:
        # P6-T05: the lock check runs BEFORE credential verification — a locked
        # username is refused with 429 even when the password is correct.
        locked, locked_until = throttle.is_locked(body.username)
        if locked:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Account temporarily locked due to repeated failed logins",
                headers={"Retry-After": str(_retry_after_seconds(locked_until))},
            )

        user_table = Base.metadata.tables.get("user")
        if user_table is None:
            raise HTTPException(status_code=500, detail="User table not found")

        row = session.execute(
            user_table.select().where(user_table.c.username == body.username)
        ).fetchone()
        if not row:
            _record_failed_attempt(throttle, session, body.username)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

        # Verify password
        if not verify_password(body.password, row.password_hash):
            _record_failed_attempt(throttle, session, body.username)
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
                _record_failed_attempt(throttle, session, body.username)
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid TOTP code")

        # P6-T05: a successful login clears the failure count and any lockout.
        throttle.record_success(body.username)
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
    """Rotate a refresh token into a fresh access + refresh pair.

    The role is re-read from the database: the token carries no role of its
    own, and a refresh must never lose (or silently keep) a stale privilege.
    """
    jwt_mgr = _get_jwt_manager(request)
    session_factory = _get_session_factory(request)
    ip = request.client.host if request.client else "unknown"
    ua = request.headers.get("user-agent", "unknown")

    try:
        claims = jwt_mgr.verify_refresh(body.refresh_token, ip_address=ip, user_agent=ua)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from exc

    session = session_factory()
    try:
        user_table = Base.metadata.tables.get("user")
        if user_table is None:
            raise HTTPException(status_code=500, detail="User table not found")
        try:
            user_id = uuid.UUID(claims.sub)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
            ) from exc
        row = session.execute(
            user_table.select().where(user_table.c.id == user_id)
        ).fetchone()
        if row is None:
            # The account was deleted (or never existed): the token is dead.
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

        access_token = jwt_mgr.issue_access(sub=claims.sub, role=row.role)
        new_pair = jwt_mgr.issue_refresh(user_id=claims.sub, ip_address=ip, user_agent=ua)
        # ``expires_in`` describes the ACCESS token, not the refresh lifetime.
        return TokenResponse(
            access_token=access_token,
            refresh_token=new_pair.token,
            expires_in=900,
        )
    finally:
        session.close()


@router.post("/totp/setup")
def totp_setup(request: Request) -> dict[str, str]:
    """Generate TOTP secret and provisioning URI for user setup."""
    mgr = TotpManager(account_name="mike@local", issuer="Project Mike")
    secret = mgr.generate_secret()
    uri = generate_provisioning_uri(secret, "mike@local")
    return {"secret": secret, "provisioning_uri": uri}
