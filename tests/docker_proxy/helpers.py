"""Helpers to seed approval rows with one-time tokens for the token gate tests."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session  # noqa: TC002 - used at runtime by helpers

from mike_common.db import Base


def _token_hash(token: str) -> str:
    """Match the proxy's hashing (SHA-256 hex of the token)."""
    return hashlib.sha256(token.encode()).hexdigest()


def insert_approval_with_token(
    session: Session,
    *,
    approved: bool = True,
) -> tuple[uuid.UUID, str]:
    """Insert an approved ApprovalRequest carrying a fresh one-time token.

    Returns ``(approval_id, token_plaintext)``.
    """
    requester = uuid.uuid4()
    session.execute(
        Base.metadata.tables["user"].insert().values(
            id=requester,
            username=f"svc-{secrets.token_hex(4)}",
            password_hash="x",
            totp_enabled=False,
            role="user",
        )
    )

    approval_id = uuid.uuid4()
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)

    session.execute(
        Base.metadata.tables["approval_request"].insert().values(
            id=approval_id,
            requester=requester,
            actor_service="docker-proxy-test",
            action_type="run_test_container",
            summary="test container run",
            diff="{}",
            risk_level="medium",
            risk_score=0.4,
            urgency_score=0.3,
            scope_score=0.2,
            tier=2,
            tier_reasoning="unit test",
            context_profile="default_generic",
            expires_at=now + timedelta(hours=1),
            mfa_required=False,
            status="approved" if approved else "pending",
            approval_token_hash=_token_hash(token),
            created_at=now,
        )
    )
    session.commit()
    return approval_id, token


def insert_stopped_container_token(session: Session) -> tuple[str, str]:
    """Insert an approval for stopping a container; returns (container_id, token)."""
    approval_id, token = insert_approval_with_token(session)
    _ = approval_id
    return "ctr-1", token
