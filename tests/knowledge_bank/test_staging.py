"""Tests for KBStageManager (staging write path)."""

from __future__ import annotations

import hashlib
import uuid
from typing import TYPE_CHECKING

import pytest

from services.knowledge_bank.staging import (
    KBStageManager,
    StageConfig,
    ValidationError,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_stage_mini_text(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path)
    mgr = KBStageManager(config=cfg)
    content = b"hello knowledge bank"
    staged = mgr.stage(content, original_filename="note.md")
    assert staged.original_filename == "note.md"
    assert staged.file_hash == hashlib.sha256(content).hexdigest()
    assert staged.size_bytes == len(content)
    assert staged.staging_path.exists()
    assert staged.staging_path.read_bytes() == content
    assert len(staged.temp_token) == 32


def test_stage_empty_filename_detects_no_extension(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path)
    mgr = KBStageManager(config=cfg)
    staged = mgr.stage(b"data", original_filename="README")
    assert staged.original_filename == "README"


def test_stage_rejects_executable_extension(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path)
    mgr = KBStageManager(config=cfg)
    with pytest.raises(ValidationError, match="unsupported extension"):
        mgr.stage(b"binary", original_filename="shell.sh")


def test_stage_rejects_size_over_limit(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path, max_bytes=10)
    mgr = KBStageManager(config=cfg)
    with pytest.raises(ValidationError, match="exceeds max staging size"):
        mgr.stage(b"x" * 11, original_filename="note.txt")


def test_stage_uuid_in_path(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path)
    mgr = KBStageManager(config=cfg)
    staged = mgr.stage(b"payload", original_filename="doc.pdf")
    # temp_token is hex; staging path includes it.
    assert staged.temp_token in staged.staging_path.name


def test_commit_hash_contains_expected_fields(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path)
    mgr = KBStageManager(config=cfg)
    staged = mgr.stage(b"content", original_filename="file.txt")
    row = mgr.commit_hash(staged)
    assert row["file_hash"] == staged.file_hash
    assert row["size_bytes"] == staged.size_bytes
    assert row["original_filename"] == staged.original_filename
    assert row["staging_temp_token"] == staged.temp_token


def test_stage_preserves_bytes(tmp_path: Path) -> None:
    cfg = StageConfig(staging_root=tmp_path)
    mgr = KBStageManager(config=cfg)
    data = uuid.uuid4().bytes
    staged = mgr.stage(data, original_filename="blob.png")
    assert staged.staging_path.read_bytes() == data
