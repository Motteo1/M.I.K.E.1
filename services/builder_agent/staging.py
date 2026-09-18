"""Staging compositor — SHA-256 hash verification before staging.

§4.5 step 4: Builder Agent POSTs file hashes + list to API GW.  API GW
instructs staging-compositor to copy from Builder tmpfs into the host
workspace ONLY IF all hashes match.

``StagingCompositor`` validates that every file on disk matches the
builder-reported hash before writing to the staging directory.
"""

from __future__ import annotations

from collections.abc import Callable  # noqa: TC003 - runtime use in factory type
from dataclasses import dataclass

__all__ = ["HashMismatchError", "StagingCompositor", "StagingResult"]


class HashMismatchError(RuntimeError):
    """A file's actual hash does not match the builder-reported hash."""


@dataclass(frozen=True, slots=True)
class StagingResult:
    success: bool
    files_staged: int
    files_rejected: int


class StagingCompositor:
    """Verifies hashes and copies files from builder tmpfs → host staging."""

    def __init__(
        self,
        *,
        reader: Callable[[str], bytes],
        writer: Callable[[str, bytes], None],
    ) -> None:
        self._reader = reader
        self._writer = writer

    def finalize(
        self,
        builder_hashes: dict[str, str],
        workspace: str,
        staging: str,
    ) -> StagingResult:
        if not builder_hashes:
            raise ValueError("builder_hashes must not be empty")
        files_staged = 0
        files_rejected = 0
        for filename, expected_hash in builder_hashes.items():
            actual = self._reader(f"{workspace}/{filename}")
            import hashlib
            actual_hash = hashlib.sha256(actual).hexdigest()
            if actual_hash != expected_hash:
                files_rejected += 1
                raise HashMismatchError(
                    f"hash mismatch for {filename}: "
                    f"expected {expected_hash}, got {actual_hash}"
                )
            self._writer(f"{staging}/{filename}", actual)
            files_staged += 1
        return StagingResult(
            success=files_rejected == 0,
            files_staged=files_staged,
            files_rejected=files_rejected,
        )
