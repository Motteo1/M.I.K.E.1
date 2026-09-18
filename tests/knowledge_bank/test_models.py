"""Tests for text parsing helpers and Pydantic models."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError as PydanticValidationError

from services.knowledge_bank.models import (
    KnowledgeDomainCreate,
    KnowledgeFormat,
    KnowledgeItemCreate,
    KnowledgeItemForPost,
    KnowledgeItemStatus,
    KnowledgeItemType,
    KnowledgeSource,
)
from services.knowledge_bank.parsers.text_parser import decode_text, detect_encoding


class TestTextParser:
    def test_detect_utf8(self) -> None:
        assert detect_encoding("héllo wörld".encode()) == "utf-8"

    def test_detect_empty(self) -> None:
        assert detect_encoding(b"") == "utf-8"

    def test_detect_latin1_fallback(self) -> None:
        # 0xE9 is é in latin-1 but invalid as standalone UTF-8.
        raw = b"caf\xe9"
        assert detect_encoding(raw) == "latin-1"

    def test_decode_text_utf8(self) -> None:
        assert decode_text("naïve".encode()) == "naïve"

    def test_decode_text_latin1(self) -> None:
        assert decode_text(b"caf\xe9") == "café"

    def test_decode_never_raises(self) -> None:
        # Arbitrary bytes must not raise.
        decode_text(bytes(range(256)))


class TestEnums:
    def test_item_type_values(self) -> None:
        assert KnowledgeItemType.NOTE.value == "note"
        assert KnowledgeItemType.AUTO_DISCOVERED.value == "auto_discovered"

    def test_source_values(self) -> None:
        assert KnowledgeSource.MANUAL.value == "manual"
        assert KnowledgeSource.UPLOADED.value == "uploaded"

    def test_format_values(self) -> None:
        assert KnowledgeFormat.PDF.value == "pdf"
        assert KnowledgeFormat.MD.value == "md"

    def test_status_values(self) -> None:
        assert KnowledgeItemStatus.STAGED.value == "staged"
        assert KnowledgeItemStatus.ACTIVE.value == "active"


class TestDomainModels:
    def test_domain_create_valid(self) -> None:
        d = KnowledgeDomainCreate(name="Engineering", is_system=True)
        assert d.name == "Engineering"
        assert d.is_system is True
        assert d.parent_id is None

    def test_domain_name_required(self) -> None:
        with pytest.raises(PydanticValidationError):
            KnowledgeDomainCreate(name="")

    def test_domain_name_too_long(self) -> None:
        with pytest.raises(PydanticValidationError):
            KnowledgeDomainCreate(name="x" * 129)


class TestItemModels:
    def _item_kwargs(self) -> dict[str, object]:
        return {
            "title": "Design notes",
            "type": KnowledgeItemType.NOTE,
            "format": KnowledgeFormat.MD,
            "source": KnowledgeSource.MANUAL,
            "domain_id": uuid.uuid4(),
        }

    def test_item_create_valid(self) -> None:
        item = KnowledgeItemCreate(**self._item_kwargs())
        assert item.tags == []
        assert item.ocr_extracted is False

    def test_item_title_required(self) -> None:
        kwargs = self._item_kwargs() | {"title": ""}
        with pytest.raises(PydanticValidationError):
            KnowledgeItemCreate(**kwargs)

    def test_item_tags_reject_non_strings(self) -> None:
        kwargs = self._item_kwargs() | {"tags": [1, 2, 3]}
        with pytest.raises(PydanticValidationError):
            KnowledgeItemCreate(**kwargs)

    def test_item_tags_must_be_list(self) -> None:
        kwargs = self._item_kwargs() | {"tags": "not-a-list"}
        with pytest.raises(PydanticValidationError):
            KnowledgeItemCreate(**kwargs)

    def test_item_for_post_requires_hash(self) -> None:
        base = self._item_kwargs() | {
            "size_bytes": 10,
            "original_filename": "note.md",
        }
        with pytest.raises(PydanticValidationError):
            KnowledgeItemForPost(**base)
        post = KnowledgeItemForPost(**base, file_hash="a" * 64)
        assert post.file_hash == "a" * 64

    def test_item_for_post_size_must_be_non_negative(self) -> None:
        base = self._item_kwargs() | {
            "size_bytes": -1,
            "original_filename": "note.md",
            "file_hash": "a" * 64,
        }
        with pytest.raises(PydanticValidationError):
            KnowledgeItemForPost(**base)
