"""News / search / weather-adjacent tables: news_item, search_query,
search_result (ARCHITECTURE.md 2.6)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Double,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import GUID, StringArray


class NewsItem(UUIDPkMixin, Base):
    """``news_item`` — deduplicated scored news article per user."""

    __tablename__ = "news_item"
    __table_args__ = (
        Index("uq_news_item_user_content_hash", "user_id", "content_hash", unique=True),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    relevance_score: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    matched_keywords: Mapped[list[str]] = mapped_column(
        StringArray(), nullable=False, default=list
    )
    is_breakthrough: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SearchQuery(UUIDPkMixin, TimestampMixin, Base):
    """``search_query`` — scheduled external search definition (search-net)."""

    __tablename__ = "search_query"

    user_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    query_text: Mapped[str] = mapped_column(String(1024), nullable=False)
    sources: Mapped[list[str]] = mapped_column(StringArray(), nullable=False)
    schedule: Mapped[str] = mapped_column(String(64), nullable=False)  # cron expr
    relevance_threshold: Mapped[float] = mapped_column(
        Double, nullable=False, default=0.5
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_run_status: Mapped[str | None] = mapped_column(String(16), nullable=True)


class SearchResult(UUIDPkMixin, Base):
    """``search_result`` — per-run results with interest scoring."""

    __tablename__ = "search_result"
    __table_args__ = (Index("ix_search_result_query_fetched", "query_id", "fetched_at"),)

    query_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("search_query.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(1024), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    snippet: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)  # LLM
    relevance_score: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    matched_interests: Mapped[list[str]] = mapped_column(
        StringArray(), nullable=False, default=list
    )
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


__all__ = ["NewsItem", "SearchQuery", "SearchResult"]
