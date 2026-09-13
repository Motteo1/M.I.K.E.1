"""PathValidator — traversal, symlink, null-byte, absolute-escape blocking (P2-T03)."""

from __future__ import annotations

import os
from pathlib import Path


class PathValidationError(Exception):
    """Raised when a path violates validation rules."""


class PathValidator:
    """Validate paths stay within an allowed root directory.

    Blocks:
    - ``../`` traversal (even if embedded in middle components)
    - Absolute paths escaping root
    - Symbolic link escapes
    - Null bytes
    - Empty / ``.`` / ``..`` alone
    """

    def __init__(self, allowed_root: str) -> None:
        self.root = Path(os.path.abspath(allowed_root))

    def validate(self, requested_path: str) -> str:
        """Validate and return the resolved absolute path.

        Raises ``PathValidationError`` if the path escapes the root.
        """
        if not requested_path:
            raise PathValidationError("Empty path not allowed")

        # Null byte check
        if "\x00" in requested_path:
            raise PathValidationError("Null bytes not allowed in path")

        # Reject bare ``.`` or ``..``
        stripped = requested_path.strip("/")
        if stripped in ("", ".", ".."):
            raise PathValidationError(f"Invalid path component: {requested_path!r}")

        # Reject traversal patterns in any component
        parts = Path(requested_path).parts
        for part in parts:
            if part in (".", ".."):
                raise PathValidationError(
                    f"Path traversal detected in {requested_path!r}"
                )

        # Resolve the candidate against root
        if os.path.isabs(requested_path):
            candidate = Path(os.path.abspath(requested_path))
        else:
            candidate = self.root / requested_path

        resolved = candidate.resolve()

        # Check resolved path is within root
        if not _is_within(resolved, self.root):
            raise PathValidationError(
                f"Path {requested_path!r} escapes allowed root {self.root}"
            )

        # Check for symlink escape — walk components and verify each one
        # is not a symlink pointing outside root
        self._check_symlink_escape(resolved)

        return str(resolved)

    def _check_symlink_escape(self, resolved: Path) -> None:
        """Walk the path from root upward, verifying no symlink points outside."""
        # Walk from resolved up to root and check each symlink component
        parts_to_check: list[Path] = []
        current = resolved
        while current != current.parent and current != self.root:
            if current.is_symlink():
                link_target = current.resolve()
                if not _is_within(link_target, self.root):
                    raise PathValidationError(
                        f"Symlink {current} escapes root (targets {link_target})"
                    )
            parts_to_check.append(current)
            current = current.parent


def _is_within(child: Path, parent: Path) -> bool:
    """Return True if *child* is equal to or under *parent*."""
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False
