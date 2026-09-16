"""Malware / safety scanning for knowledge-bank uploads.

ARCHITECTURE.md §4.6: ClamAV or fallback size+type+extension whitelist.

Gating rules (5-layer prompt-injection / KB-protection overlap):
  - Allowed extensions ONLY: .md .txt .pdf .docx .png .jpg .jpeg .gif .mp3 .wav .epub
  - MAX SIZE: 100 MB total; 50 MB per PDF; 10 MB per image
  - Executable magic bytes → suspicious
  - Unsupported extension → suspicious
"""

from __future__ import annotations

from .models import ScanResult, ScanStatus
from .scanner import MalwareScanner

__all__ = ["MalwareScanner", "ScanResult", "ScanStatus"]
