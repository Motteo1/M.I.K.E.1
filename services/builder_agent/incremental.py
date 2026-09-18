"""Incremental regeneration (enhancement #5).

Instead of full regeneration, sends existing files + a user instruction
to the LLM so it emits only changed/new files.  The LLM sees the full
file list for context but is instructed to emit only diffs.
"""

from __future__ import annotations

from collections.abc import Callable  # noqa: TC003 - runtime use in factory type
from dataclasses import dataclass

from services.builder_agent.generator import GeneratedFile  # noqa: TC001 - runtime use in factory type

__all__ = ["IncrementalRegenerator", "IncrementalResult"]


@dataclass(frozen=True, slots=True)
class IncrementalResult:
    files: tuple[GeneratedFile, ...]
    diff_summary: str
    rounds: int = 1


class IncrementalRegenerator:
    """Diff-aware regeneration: existing context → targeted LLM call."""

    def __init__(self, *, llm_fn: Callable[[list[GeneratedFile], str], list[GeneratedFile]]) -> None:
        self._llm_fn = llm_fn

    def regenerate(
        self,
        existing: list[GeneratedFile],
        instruction: str,
    ) -> IncrementalResult:
        new_files = self._llm_fn(existing, instruction)
        added = [f for f in new_files if f.path not in {e.path for e in existing}]
        modified = [
            f for f in new_files
            if f.path in {e.path for e in existing}
            and next(e for e in existing if e.path == f.path).sha256 != f.sha256
        ]
        parts = []
        if added:
            parts.append(f"Added {', '.join(f.path for f in added)}")
        if modified:
            parts.append(f"Modified {', '.join(f.path for f in modified)}")
        removed = [e for e in existing if e.path not in {f.path for f in new_files}]
        if removed:
            parts.append(f"Removed {', '.join(f.path for f in removed)}")
        summary = "; ".join(parts) if parts else "No changes"

        return IncrementalResult(
            files=tuple(new_files),
            diff_summary=summary,
        )
