"""Security pre-scan — scans generated files for hardcoded secrets and
high-entropy strings before any file touches the knowledge bank.

Uses Shannon entropy detection (inspired by §4.4 Layer 4 output validation
entropy scan) and regex pattern matching for known secret formats (AWS keys,
API keys, tokens, passwords).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from services.builder_agent.generator import GeneratedFile

__all__ = ["SecretFinding", "SecurityPreScan", "SecurityScanResult"]

# §4.4 Layer 4: "Shannon entropy > 4.2 in any 64-char run → flag"
_DEFAULT_MIN_ENTROPY = 4.2

_SECRET_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("AWS Access Key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}")),
    ("Bearer Token", re.compile(r"bearer\s+[A-Za-z0-9._-]{10,}", re.IGNORECASE)),
    ("API Key", re.compile(r"""(?:api[_-]?key|apikey)\s*[=:]\s*['\"][^'\"]{8,}['\"]""", re.IGNORECASE)),
    ("Secret Assignment", re.compile(r"""(?:secret|password|passwd)\s*[=:]\s*['\"][^'\"]{4,}['\"]""", re.IGNORECASE)),
    ("Private Key Block", re.compile(r"-----BEGIN\s+(RSA\s+)?PRIVATE\s+KEY-----")),
    ("Connection String", re.compile(r"(?:mongodb|postgres|mysql)://[^\s]{10,}", re.IGNORECASE)),
)


@dataclass(frozen=True, slots=True)
class SecretFinding:
    file: str
    line: int
    pattern: str
    matched: str  # truncated preview
    entropy: float | None = None


@dataclass(slots=True)
class SecurityScanResult:
    clean: bool
    findings: list[SecretFinding] = field(default_factory=list)


class SecurityPreScan:
    """Scans generated files for secrets before staging."""

    def __init__(self, min_entropy: float = _DEFAULT_MIN_ENTROPY) -> None:
        self._min_entropy = min_entropy

    def scan(self, files: list[GeneratedFile]) -> SecurityScanResult:
        findings: list[SecretFinding] = []
        for gf in files:
            findings.extend(self._scan_file(gf))
        return SecurityScanResult(clean=len(findings) == 0, findings=findings)

    def _scan_file(self, gf: GeneratedFile) -> list[SecretFinding]:
        findings: list[SecretFinding] = []
        lines = gf.content.splitlines()
        for line_num, line in enumerate(lines, start=1):
            for name, pattern in _SECRET_PATTERNS:
                match = pattern.search(line)
                if match:
                    findings.append(SecretFinding(
                        file=gf.path,
                        line=line_num,
                        pattern=name,
                        matched=match.group()[:80],
                    ))
            # Shannon entropy scan on 64-char windows
            for window_start in range(0, max(0, len(line) - 63)):
                window = line[window_start:window_start + 64]
                ent = _shannon_entropy(window)
                if ent >= self._min_entropy and not window.strip().startswith("#"):
                    findings.append(SecretFinding(
                        file=gf.path,
                        line=line_num,
                        pattern="High Entropy",
                        matched=window[:48] + "…",
                        entropy=round(ent, 2),
                    ))
                    break  # one per line is enough
        return findings


def _shannon_entropy(text: str) -> float:
    """Compute Shannon entropy of a string (bits per character)."""
    if not text:
        return 0.0
    freq: dict[str, int] = {}
    for ch in text:
        freq[ch] = freq.get(ch, 0) + 1
    length = len(text)
    return -sum((count / length) * math.log2(count / length) for count in freq.values())
