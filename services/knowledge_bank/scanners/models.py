"""Scan result types for the knowledge-bank malware scanner."""

from __future__ import annotations

from dataclasses import dataclass


class ScanStatus:
    """Allowed scan outcomes (also used as string tags in the DB)."""

    CLEAN = "clean"
    SUSPICIOUS = "suspicious"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class ScanResult:
    """Outcome of scanning a single candidate file."""

    status: str  # clean | suspicious | skipped
    scan_id: str  # UUID text
    reason: str | None = None
    metadata: dict[str, object] | None = None
