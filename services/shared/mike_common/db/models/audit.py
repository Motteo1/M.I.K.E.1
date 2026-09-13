"""Immutable audit log table (ARCHITECTURE.md 2.5).

Immutability is enforced at the database-role level (Phase 4 compose grants:
INSERT/SELECT only for ``app_role``); the model deliberately defines no
``onupdate`` behaviour and services must never emit UPDATE/DELETE against it.

Note: the column is named ``metadata`` in the database (per spec); the Python
attribute is ``metadata_json`` because ``metadata`` is reserved by SQLAlchemy.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base
from mike_common.db.types import GUID, JSONText, NetworkAddress


class AuditLog(Base):
    """``audit_log`` — append-only security event log (no UPDATE/DELETE)."""

    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(
            "result IN ('success','failure','denied')",
            name="ck_audit_log_result",
        ),
        Index("ix_audit_log_timestamp", "timestamp"),
        Index("ix_audit_log_actor", "actor"),
        Index("ix_audit_log_action", "action"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    target: Mapped[str] = mapped_column(String(512), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONText(), nullable=False, default=dict
    )
    ip_address: Mapped[str | None] = mapped_column(NetworkAddress(), nullable=True)
    request_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    result: Mapped[str] = mapped_column(String(8), nullable=False)


__all__ = ["AuditLog"]
