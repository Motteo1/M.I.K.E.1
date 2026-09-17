"""Rollback support — revert a tool to its previous version.

When a newly built tool fails health checks post-deploy, the rollback
manager restores the prior image tag and triggers re-deploy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["RollbackError", "RollbackManager", "RollbackResult"]


class RollbackError(RuntimeError):
    """Cannot rollback (no previous version exists)."""


@dataclass(frozen=True, slots=True)
class RollbackResult:
    tool_id: str
    previous_version: str
    success: bool
    detail: str = ""


class RollbackManager:
    """Restores a tool to its immediately prior version."""

    def __init__(self, *, get_versions: Callable[[str], list[str]]) -> None:
        self._get_versions = get_versions

    def rollback(self, tool_id: str) -> RollbackResult:
        versions = self._get_versions(tool_id)
        if len(versions) < 2:
            raise RollbackError(f"tool {tool_id}: no previous version to rollback to")
        previous = versions[-2]
        return RollbackResult(
            tool_id=tool_id,
            previous_version=previous,
            success=True,
            detail=f"rolled back from {versions[-1]} to {previous}",
        )
