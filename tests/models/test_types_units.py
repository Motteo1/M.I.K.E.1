"""Unit tests for custom dialect-guarded types (both dialect branches)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect

from mike_common.db.base import Base, TimestampMixin, UUIDPkMixin
from mike_common.db.types import (
    GUID,
    TIMESTAMPZ,
    BigSerialPk,
    JSONText,
    NetworkAddress,
    StringArray,
)

PG = cast("Dialect", postgresql.dialect())  # type: ignore[no-untyped-call]

SQ = cast("Dialect", sqlite.dialect())



class TestGUID:
    def test_pg_impl_is_native_uuid(self) -> None:
        assert isinstance(GUID().load_dialect_impl(PG), postgresql.UUID)

    def test_sqlite_impl_is_string(self) -> None:
        from sqlalchemy import String

        impl = GUID().load_dialect_impl(SQ)
        assert isinstance(impl, String) and impl.length == 32

    def test_sqlite_binds_canonical_hex(self) -> None:
        u = uuid.uuid4()
        assert GUID().process_bind_param(u, SQ) == u.hex

    def test_sqlite_binds_str_input(self) -> None:
        u = uuid.uuid4()
        assert GUID().process_bind_param(str(u), SQ) == u.hex

    def test_sqlite_result_roundtrip(self) -> None:
        u = uuid.uuid4()
        out = GUID().process_result_value(u.hex, SQ)
        assert out == u

    def test_pg_binds_passthrough(self) -> None:
        u = uuid.uuid4()
        assert GUID().process_bind_param(u, PG) is u
        assert GUID().process_result_value(u, PG) is u

    def test_none_passthrough(self) -> None:
        assert GUID().process_bind_param(None, SQ) is None
        assert GUID().process_result_value(None, SQ) is None


class TestJSONText:
    def test_pg_impl_is_jsonb(self) -> None:
        assert isinstance(JSONText().load_dialect_impl(PG), JSONB)

    def test_sqlite_binds_json_dumps(self) -> None:
        assert JSONText().process_bind_param({"a": 1}, SQ) == '{"a": 1}'

    def test_sqlite_result_loads(self) -> None:
        assert JSONText().process_result_value('{"a": 1}', SQ) == {"a": 1}

    def test_pg_passthrough(self) -> None:
        payload = {"a": [1, 2]}
        assert JSONText().process_bind_param(payload, PG) is payload
        assert JSONText().process_result_value(payload, PG) is payload


class TestStringArray:
    def test_pg_impl_is_text_array(self) -> None:
        arr = StringArray().load_dialect_impl(PG)
        assert isinstance(arr, postgresql.ARRAY)

    def test_sqlite_json_roundtrip(self) -> None:
        tags = ["a", "b"]
        bound = StringArray().process_bind_param(tags, SQ)
        assert StringArray().process_result_value(bound, SQ) == tags


class TestTIMESTAMPZ:
    def test_pg_impl_is_tz_aware(self) -> None:
        ts = cast("Any", TIMESTAMPZ().load_dialect_impl(PG))
        assert ts.timezone is True

    def test_sqlite_impl_is_naive(self) -> None:
        ts = cast("Any", TIMESTAMPZ().load_dialect_impl(SQ))
        assert ts.timezone is False

    def test_datetime_roundtrip(self) -> None:
        now = datetime.now(UTC)
        assert TIMESTAMPZ().process_bind_param(now, SQ) is now
        assert TIMESTAMPZ().process_result_value(now, SQ) is now


class TestNetworkAddress:
    def test_pg_impl_is_inet(self) -> None:
        assert isinstance(NetworkAddress().load_dialect_impl(PG), postgresql.INET)

    def test_sqlite_impl_is_varchar(self) -> None:
        from sqlalchemy import String

        na = NetworkAddress().load_dialect_impl(SQ)
        assert isinstance(na, String) and na.length == 64

    def test_passthrough(self) -> None:
        assert NetworkAddress().process_bind_param("10.0.0.1", SQ) == "10.0.0.1"


def test_bigserial_pk_variants() -> None:
    """BIGSERIAL renders on PG DDL; INTEGER autoincrement on SQLite DDL."""
    from sqlalchemy import Column, MetaData, Table
    from sqlalchemy.dialects import postgresql as pg_d
    from sqlalchemy.schema import CreateTable

    meta = MetaData()
    table = Table("t_probe", meta, Column("id", BigSerialPk(), primary_key=True))
    pg_ddl = str(CreateTable(table).compile(dialect=cast("Dialect", pg_d.dialect()))).lower()  # type: ignore[no-untyped-call]

    sq_ddl = str(CreateTable(table).compile(dialect=SQ)).lower()
    assert "bigserial" in pg_ddl
    assert "integer" in sq_ddl


def test_mixins_and_to_dict(dbsession) -> None:  # type: ignore[no-untyped-def]
    from mike_common.db.models import User

    u = User(username="dict-user", password_hash="x")
    dbsession.add(u)
    dbsession.commit()
    d = u.to_dict()
    assert d["username"] == "dict-user"
    assert isinstance(d["id"], uuid.UUID)
    assert "auto_allow_paths" in d
    # Mixins are usable directly
    assert hasattr(UUIDPkMixin, "id")
    assert hasattr(TimestampMixin, "created_at")


def test_dialect_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    from mike_common.db import dialect

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h:5432/mike")
    assert dialect.is_postgresql() is True
    assert dialect.is_sqlite() is False

    monkeypatch.setenv("DATABASE_URL", "sqlite:///./x.db")
    assert dialect.is_postgresql() is False
    assert dialect.is_sqlite() is True


def test_shared_types_enums() -> None:
    """Enums import cleanly and expose expected members (P2-T02 contract)."""
    from mike_common.types import (
        ApprovalStatus,
        ApprovalTier,
        BuilderJobStatus,
        KnowledgeItemStatus,
        KnowledgeItemType,
        TaskStatus,
    )

    assert ApprovalTier.ALL == (0, 1, 2, 3)
    assert ApprovalStatus.PENDING.value == "pending"
    assert KnowledgeItemType.AUTO_DISCOVERED.value == "auto_discovered"
    assert KnowledgeItemStatus.STAGED.value == "staged"
    assert TaskStatus.DONE.value == "done"
    assert BuilderJobStatus.AWAITING_APPROVAL.value == "awaiting_approval"


def test_base_metadata_naming_convention() -> None:
    from mike_common.db.base import NAMING_CONVENTION

    assert NAMING_CONVENTION["fk"] == "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"
    assert set(Base.metadata.tables) >= {"user", "approval_request"}
