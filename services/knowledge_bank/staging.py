"""Staging helpers for the knowledge-bank write path.

ARCHITECTURE.md §4.6 (Approval Token Flow):
  1. API GW receives propose/upload
  2. KB Service writes file to staging dir with temp name
  3. SHA-256 recorded to knowledge_item(hash) with status=staged
  4. On approval → finalize (move staged → live)

This module models the staging step (steps 2-3).  It does NOT touch
git; that is done by the finalize pipeline (implemented in finalize.py,
P3-T05).
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from pathlib import Path

MAX_STAGING_BYTES: Final[int] = 100 * 1024 * 1024  # 100 MB


class ValidationError(Exception):
    """Raised when a staged file fails validation (size, hash, etc.)."""


@dataclass(frozen=True)
class StagedFile:
    """A file that has been safely written to the staging area."""

    staging_path: Path
    original_filename: str
    file_hash: str  # hex SHA-256
    size_bytes: int
    temp_token: str  # one-time token used for the staging filename


@dataclass
class StageConfig:
    """Configuration for the staging manager."""

    staging_root: Path
    max_bytes: int = MAX_STAGING_BYTES
    allowed_extensions: frozenset[str] = frozenset({
        "md", "txt", "pdf", "docx", "png", "jpg", "jpeg", "gif", "mp3", "wav", "epub",
    })


class KBStageManager:
    """Writes incoming files into a staging directory with a one-time token.

    Responsibilities:
      - Validate size + extension
      - Compute SHA-256 hash
      - Write to a temp-named file under ``staging_root/<token>_<original>``
      - Return a ``StagedFile`` that can later be finalized
    """

    def __init__(
        self,
        config: StageConfig | None = None,
        *,
        staging_root: Path | None = None,
        max_bytes: int = MAX_STAGING_BYTES,
    ) -> None:
        if config is not None:
            self._config = config
        else:
            if staging_root is None:
                raise ValueError("staging_root is required")
            self._config = StageConfig(staging_root=staging_root, max_bytes=max_bytes)

        self._config.staging_root.mkdir(parents=True, exist_ok=True)

    def stage(
        self,
        content: bytes,
        original_filename: str,
        file_type: str | None = None,
    ) -> StagedFile:
        """Stage *content* and return a ``StagedFile``.

        Args:
            content: Raw file bytes.
            original_filename: Original user-supplied filename.
            file_type: Optional hint (used for extension validation).

        Returns:
            StagedFile with temp token, hash, and staging path.

        Raises:
            ValidationError: If size or extension is not allowed.
        """
        size = len(content)
        if size > self._config.max_bytes:
            raise ValidationError(
                f"file exceeds max staging size {self._config.max_bytes} bytes"
            )

        ext = self._extension_from_filename(original_filename)
        if ext and ext not in self._config.allowed_extensions:
            raise ValidationError(f"unsupported extension .{ext}")

        file_hash = hashlib.sha256(content).hexdigest()
        temp_token = secrets.token_hex(16)

        safe_name = f"{temp_token}_{original_filename}"
        staging_path = self._config.staging_root / safe_name

        staging_path.write_bytes(content)

        return StagedFile(
            staging_path=staging_path,
            original_filename=original_filename,
            file_hash=file_hash,
            size_bytes=size,
            temp_token=temp_token,
        )

    def commit_hash(self, staged: StagedFile) -> dict[str, object]:
        """Return a dict suitable for inserting into knowledge_item (staged)."""
        return {
            "file_hash": staged.file_hash,
            "size_bytes": staged.size_bytes,
            "staging_temp_token": staged.temp_token,
            "original_filename": staged.original_filename,
        }

    @staticmethod
    def _extension_from_filename(filename: str) -> str:
        if "." in filename:
            return filename.rsplit(".", 1)[-1].lower()
        return ""

