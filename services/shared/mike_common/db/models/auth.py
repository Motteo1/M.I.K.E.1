"""Auth tables: user, auth_token (ARCHITECTURE.md 2.1)."""

from __future__ import annotations

import uuid
from datetime import datetime
from datetime import time as dt_time

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    Time,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, NetworkAddress, StringArray


class User(UUIDPkMixin, TimestampMixin, Base):
    """``user`` table — application users with tier/PIN/Telegram settings."""

    __tablename__ = "user"
    __table_args__ = (
        CheckConstraint("role IN ('admin','user')", name="ck_user_role"),
        CheckConstraint(
            "default_approval_tier IN (0,1,2,3)", name="ck_user_default_tier"
        ),
    )

    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)  # Argon2id
    totp_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    totp_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    ui_pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    telegram_pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    quiet_hours_start: Mapped[dt_time | None] = mapped_column(Time(), nullable=True)
    quiet_hours_end: Mapped[dt_time | None] = mapped_column(Time(), nullable=True)
    auto_allow_paths: Mapped[list[str]] = mapped_column(
        StringArray(), nullable=False, default=list
    )
    auto_allow_email_domains: Mapped[list[str]] = mapped_column(
        StringArray(), nullable=False, default=list
    )
    default_approval_tier: Mapped[int] = mapped_column(
        nullable=False, default=2, server_default="2"
    )


class AuthToken(UUIDPkMixin, Base):
    """``auth_token`` table — hashed refresh tokens, IP/UA-bound, revocable."""

    __tablename__ = "auth_token"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    ip_address: Mapped[str | None] = mapped_column(NetworkAddress(), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)


class TelegramLinkCode(UUIDPkMixin, Base):
    """``telegram_link_code`` — one-time code that binds a chat to a user.

    The UI shows the plain code once; only its hash is stored. A code expires
    after ten minutes and is marked used on redemption, so a leaked code
    cannot bind a second chat.
    """

    __tablename__ = "telegram_link_code"

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("user.id"), nullable=False, index=True
    )
    code_hash: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


__all__ = ["AuthToken", "TelegramLinkCode", "User"]
