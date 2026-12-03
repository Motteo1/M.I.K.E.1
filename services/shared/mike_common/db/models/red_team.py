"""Red-team table: ``red_team_run`` (ARCHITECTURE.md §8.7, P7-T07)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, JSONText


class RedTeamRun(UUIDPkMixin, TimestampMixin, Base):
    """One shadowed adversarial run (§8.7): seed, probes, findings, summary."""

    __tablename__ = "red_team_run"
    __table_args__ = (Index("ix_red_team_run_user_id", "user_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("user.id"), nullable=False
    )
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    probes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    findings_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    critical_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONText(), nullable=False)
    summary_md: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="complete")


__all__ = ["RedTeamRun"]
