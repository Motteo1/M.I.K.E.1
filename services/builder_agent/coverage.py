"""Coverage gate — rejects builds below a minimum coverage threshold.

Wraps pytest-cov output parsing.  The ``CoverageGate.evaluate`` method
accepts the raw stdout from a coverage report and extracts the total
percentage, comparing it against the configured minimum.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["CoverageGate", "CoverageResult"]

_COVERAGE_RE = re.compile(r"^TOTAL\s+\d+\s+\d+\s+(\d+)%", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class CoverageResult:
    passed: bool
    coverage_pct: float
    min_coverage: float
    raw_output: str


class CoverageGate:
    """Evaluates whether coverage meets the minimum threshold."""

    def __init__(self, min_coverage: float = 60.0) -> None:
        self.min_coverage = min_coverage

    def evaluate(self, coverage_output: str) -> CoverageResult:
        match = _COVERAGE_RE.search(coverage_output)
        pct = float(match.group(1)) if match else 0.0
        passed = pct >= self.min_coverage
        return CoverageResult(
            passed=passed,
            coverage_pct=pct,
            min_coverage=self.min_coverage,
            raw_output=coverage_output,
        )
