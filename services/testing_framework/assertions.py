"""Scenario assertion library (P2-T22).

Soft assertions accumulate failures with context instead of raising at the
first miss, so a scenario run reports *all* problems at once.
``assert_all`` converts them into a single ``ExpectationError``.
"""

from __future__ import annotations

from collections.abc import Iterable  # noqa: TC003
from dataclasses import dataclass
from typing import Any

__all__ = ["AssertionFailure", "AssertionLibrary", "ExpectationError"]


class ExpectationError(AssertionError):
    """Raised by ``assert_all`` when any expectation failed."""


@dataclass(frozen=True)
class AssertionFailure:
    detail: str
    expected: Any = None
    actual: Any = None


class AssertionLibrary:
    """Accumulating (soft) assertion helper."""

    def __init__(self) -> None:
        self.failures: list[AssertionFailure] = []

    def expect(self, condition: bool, detail: str) -> None:
        if not condition:
            self.failures.append(AssertionFailure(detail=detail))

    def expect_equal(self, actual: Any, expected: Any, detail: str) -> None:
        if actual != expected:
            self.failures.append(
                AssertionFailure(detail=detail, expected=expected, actual=actual)
            )

    def expect_contains(self, needle: str, haystack: str, detail: str) -> None:
        if needle not in haystack:
            self.failures.append(
                AssertionFailure(detail=detail, expected=needle, actual=haystack)
            )

    def expect_in(self, item: Any, container: Iterable[Any], detail: str) -> None:
        if item not in container:
            self.failures.append(AssertionFailure(detail=detail, expected=item))

    def assert_all(self) -> None:
        if self.failures:
            lines = [f"- {f.detail}" for f in self.failures]
            raise ExpectationError(
                f"{len(self.failures)} assertion failure(s):\n" + "\n".join(lines)
            )
