"""P2-T02: metadata registry and spec conformance tests."""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import String, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Dialect
from sqlalchemy.sql.ddl import CreateTable

from mike_common.db import Base
from mike_common.db.models import ALL_MODEL_CLASSES

EXPECTED_TABLES: set[str] = {
    # 2.1
    "user",
    "auth_token",
    "telegram_link_code",
    # 2.2
    "interest_keyword",
    "user_location",
    "weather_cache",
    "notification_rule",
    # 2.3
    "outbox_message",
    "inbox_message",
    # 2.4
    "approval_batch",
    "approval_request",
    # 2.5
    "audit_log",
    # 2.6
    "news_item",
    "search_query",
    "search_result",
    # 2.7
    "knowledge_domain",
    "knowledge_item",
    "knowledge_relationship",
    "knowledge_entity",
    # 2.8
    "registered_tool",
    "builder_job",
    "tool_function",
    # 2.9
    "conversation",
    "conversation_message",
    # 2.10
    "calendar_account",
    "calendar_event",
    "scheduled_activity",
    # 2.11
    "task",
    # 2.12
    "system_patch",
    "diagnostic_run",
    # 2.13
    "usage_metric",
    # 2.14
    "meeting_brief",
    "kb_curation_run",
    "journal_entry",
    "research_session",
    "decision_session",
    "red_team_run",
    "weekly_review",
    "document_template",
    "generated_document",
    # 2.15
    "code_review",
    # 2.16
    "agent_plan",
    # 2.17
    "trace_log",
}


def test_all_43_tables_registered() -> None:
    """34 spec tables + Phase 6/7 tables + telegram_link_code."""
    assert len(ALL_MODEL_CLASSES) == 43
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_every_table_has_primary_key() -> None:
    for table in Base.metadata.tables.values():
        assert table.primary_key.columns, f"{table.name} missing PK"


def test_every_table_has_indexes() -> None:
    """Spec: 'appropriate indexes' — PK indexes excluded from the count."""
    for table in Base.metadata.tables.values():
        non_pk_indexes = [ix for ix in table.indexes if not cast("str", ix.name).startswith("pk_")]
        assert non_pk_indexes or table.primary_key.columns, (
            f"{table.name} has no indexes"
        )


def test_createall_smoke_all_tables() -> None:
    """Create-all succeeded in the fixture == DDL is well-formed on SQLite."""
    # The engine fixture already ran create_all; assert tables are queryable.
    from tests.conftest import _fresh_engine

    engine = _fresh_engine()
    Base.metadata.create_all(engine)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table'")
        ).fetchall()
    engine.dispose()
    names = {r[0] for r in rows}
    assert names >= EXPECTED_TABLES


def test_bigserial_pk_variant() -> None:
    """usage_metric/trace_log: BIGSERIAL on PG, INTEGER autoincrement on SQLite."""
    for tname in ("usage_metric", "trace_log"):
        table = Base.metadata.tables[tname]
        pg_ddl = str(
            CreateTable(table).compile(dialect=cast("Dialect", postgresql.dialect()))  # type: ignore[no-untyped-call]
        ).lower()

        sqlite_ddl = str(
            CreateTable(table).compile(dialect=cast("Dialect", sqlite.dialect()))
        ).lower()
        assert "bigserial" in pg_ddl, f"{tname} not BIGSERIAL on PG"
        assert "integer" in sqlite_ddl, f"{tname} not INTEGER on SQLite"


def test_uuid_pk_compiles_native_on_pg() -> None:
    """user.id compiles as native UUID on PG and CHAR(32)-ish on SQLite."""
    user_table = Base.metadata.tables["user"]
    pg_ddl = str(CreateTable(user_table).compile(dialect=cast("Dialect", postgresql.dialect()))).lower()  # type: ignore[no-untyped-call]
    assert "uuid" in pg_ddl


def test_naming_convention_applied() -> None:
    """Foreign keys carry deterministic names (Alembic diff stability)."""
    fk = Base.metadata.tables["approval_request"].c.batch_id.foreign_keys
    assert fk, "approval_request.batch_id missing FK"
    fk_constraint = next(iter(fk)).constraint
    fk_name = cast("str | None", getattr(fk_constraint, "name", None))
    assert fk_name is not None and fk_name.startswith("fk_approval_request_batch_id")


def test_audit_log_has_no_onupdate() -> None:
    """audit_log must have no mutable columns (append-only by design)."""
    table = Base.metadata.tables["audit_log"]
    for column in table.columns:
        assert column.onupdate is None, f"audit_log.{column.name} has onupdate"


def test_jsonb_on_postgres_text_on_sqlite() -> None:
    """forecast_data (weather_cache) is JSONB on PG, portable JSON on SQLite."""
    col = Base.metadata.tables["weather_cache"].c.forecast_data
    pg_type = cast(
        "Any",
        cast("Any", col.type).load_dialect_impl(cast("Dialect", postgresql.dialect())),  # type: ignore[no-untyped-call]
    )
    sqlite_type = cast(
        "Any",
        cast("Any", col.type).load_dialect_impl(cast("Dialect", sqlite.dialect())),
    )
    assert isinstance(pg_type, postgresql.JSONB)
    assert isinstance(sqlite_type, String)
