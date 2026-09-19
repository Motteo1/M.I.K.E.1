"""Secrets scan (TruffleHog-equivalent, P3-T10).

Scans git-tracked source files for known credential formats and
high-entropy strings.  Runs as part of the P3-T10 static-analysis gate:

    .venv/bin/python scripts/secrets_scan.py

Exit code 1 = findings (real secrets must never be committed).
"""

from __future__ import annotations

import math
import re
import subprocess  # nosec B404 - script CLI lists git-tracked files only
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("AWS Key", re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}")),
    ("GitHub PAT", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("Slack Token", re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}")),
    ("Private Key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Stripe Key", re.compile(r"(?:sk|pk)_(?:live|test)_[A-Za-z0-9]{20,}")),
    ("Telegram Bot", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b")),
    ("Google API", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("Generic Bearer", re.compile(r"bearer\s+[A-Za-z0-9._~+/=-]{32,}", re.I)),
    (
        "Password Assign",
        re.compile(
            r"""(?:password|passwd|secret|api_key|apikey|token)\s*[:=]\s*['"][^'"]{20,}['"]""",
            re.I,
        ),
    ),
]

#: Lines containing these are pattern *definitions* (scanners/scanner tests),
#: not secrets.
DEFINITION_MARKERS = ("re.compile", "PATTERNS", "secret_patterns", "r\"(?:AKIA")

#: AWS's canonical documentation example key — reserved by AWS, never real.
DOC_EXAMPLE_KEYS = ("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI")


def is_accepted(line: str) -> bool:
    """True when the finding is explicitly annotated as a fake fixture.

    Convention (mirrors gitleaks/TruffleHog allowlists):
        API_KEY = "sk-1234..."  # secrets-scan: ok <reason>
    """
    return "# secrets-scan: ok" in line


def entropy(text: str) -> float:
    if not text:
        return 0.0
    freq: dict[str, int] = {}
    for ch in text:
        freq[ch] = freq.get(ch, 0) + 1
    return -sum((n / len(text)) * math.log2(n / len(text)) for n in freq.values())


def tracked_files() -> list[Path]:
    out = subprocess.run(  # nosec B603, B607 - fixed argv["git", "ls-files"], no shell
        [
            "git", "ls-files",
            "*.py", "*.ts", "*.tsx", "*.toml", "*.ini", "*.md",
            "*.example", "*.yml", "*.yaml", "*.json", "*.sh",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [Path(f) for f in out if Path(f).exists()]


def main() -> int:
    findings: list[tuple[str, int, str, str]] = []
    files = tracked_files()
    for path in files:
        try:
            lines = path.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for lineno, line in enumerate(lines, 1):
            if any(marker in line for marker in DEFINITION_MARKERS):
                continue
            if is_accepted(line):
                continue
            for name, rx in PATTERNS:
                match = rx.search(line)
                if not match:
                    continue
                token = match.group()
                if any(doc_key in token for doc_key in DOC_EXAMPLE_KEYS):
                    continue
                strict_format = name not in ("Generic Bearer", "Password Assign")
                if strict_format or entropy(token) > 3.5:
                    findings.append((str(path), lineno, name, token[:50]))

    print(f"Scanned {len(files)} tracked files")
    print(f"Findings: {len(findings)}")
    for fpath, lineno, name, token in findings[:20]:
        print(f"  {fpath}:{lineno} {name}: {token}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
