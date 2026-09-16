"""Fall-back malware / safety scanner for knowledge-bank uploads.

When ClamAV is reachable the scanner would delegate to it; in this
workspace we implement the fallback rules from ARCHITECTURE.md §4.6
(size limits, extension whitelist, executable magic bytes).

Rules (hard limits):
  - Allowed extensions ONLY: .md .txt .pdf .docx .png .jpg .jpeg .gif .mp3 .wav .epub
  - MAX SIZE: 100 MB total; 50 MB per PDF; 10 MB per image
  - Executable magic bytes → suspicious
  - Unsupported extension → suspicious
"""

from __future__ import annotations

import uuid
from typing import Final

from .models import ScanResult, ScanStatus

# Allowed extensions (lowercase, no dot).  Matches ARCHITECTURE.md §4.6.
_ALLOWED_EXTENSIONS: Final[frozenset[str]] = frozenset({
    "md", "txt", "pdf", "docx", "png", "jpg", "jpeg", "gif", "mp3", "wav", "epub",
})

# Executable magic bytes (first 4 bytes of file).
_EXECUTABLE_MAGIC: Final[frozenset[bytes]] = frozenset({
    b"\x7fELF",  # ELF executable / shared object
    b"MZ",       # DOS / Windows PE
    b"\xca\xfe\xba\xbe",  # Mach-O fat binary (big-endian)
    b"\xce\xfa\xed\xfe",  # Mach-O (little-endian)
    b"\xfe\xed\xfa\xce",  # Mach-O (big-endian 32-bit)
    b"\xfe\xed\xfa\xcf",  # Mach-O (64-bit)
})

_MAX_BYTES_TOTAL: Final[int] = 100 * 1024 * 1024   # 100 MB
_MAX_BYTES_PDF: Final[int] = 50 * 1024 * 1024      # 50 MB
_MAX_BYTES_IMAGE: Final[int] = 10 * 1024 * 1024    # 10 MB


def _extension_from_filename(filename: str, /) -> str:
    """Return lowercase extension without leading dot, or empty string."""
    if "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return ""


def _is_executable_magic(content: bytes, /) -> bool:
    return any(content.startswith(magic) for magic in _EXECUTABLE_MAGIC)


class MalwareScanner:
    """Fallback safety scanner implementing ARCHITECTURE.md §4.6 limits.

    Attributes:
        max_bytes_total: Maximum file size in bytes (default 100 MB).
        max_bytes_pdf: Maximum PDF size in bytes (default 50 MB).
        max_bytes_image: Maximum image size in bytes (default 10 MB).
    """

    def __init__(
        self,
        max_bytes_total: int | None = None,
        max_bytes_pdf: int | None = None,
        max_bytes_image: int | None = None,
    ) -> None:
        self.max_bytes_total = max_bytes_total or _MAX_BYTES_TOTAL
        self.max_bytes_pdf = max_bytes_pdf or _MAX_BYTES_PDF
        self.max_bytes_image = max_bytes_image or _MAX_BYTES_IMAGE

    def scan(
        self,
        content: bytes,
        /,
        filename: str,
        file_type: str | None = None,
        expected_mime: str | None = None,
    ) -> ScanResult:
        """Scan *content* and return a ScanResult.

        Args:
            content: Raw file bytes.
            filename: Original filename (used for extension + size heuristics).
            file_type: Optional hint (e.g. 'pdf', 'docx', 'png').
            expected_mime: Optional MIME type hint.

        Returns:
            ScanResult with status in {clean, suspicious, skipped}.
        """
        ext = _extension_from_filename(filename)

        # 1) Unsupported extension
        if ext and ext not in _ALLOWED_EXTENSIONS:
            return ScanResult(
                status=ScanStatus.SUSPICIOUS,
                scan_id=str(uuid.uuid4()),
                reason=f"unsupported extension .{ext}",
            )

        # 2) Total size
        size = len(content)
        if size > self.max_bytes_total:
            return ScanResult(
                status=ScanStatus.SUSPICIOUS,
                scan_id=str(uuid.uuid4()),
                reason=f"exceeds max total size {self.max_bytes_total} bytes",
            )

        # 3) Type-specific size limits
        file_type_lower = (file_type or "").lower()
        if (file_type_lower == "pdf" or ext == "pdf") and size > self.max_bytes_pdf:
            return ScanResult(
                status=ScanStatus.SUSPICIOUS,
                scan_id=str(uuid.uuid4()),
                reason=f"PDF exceeds max size {self.max_bytes_pdf} bytes",
            )

        if (
            ext in {"png", "jpg", "jpeg", "gif"} or file_type_lower in {"png", "jpg", "jpeg", "gif"}
        ) and size > self.max_bytes_image:
            return ScanResult(
                status=ScanStatus.SUSPICIOUS,
                scan_id=str(uuid.uuid4()),
                reason=f"image exceeds max size {self.max_bytes_image} bytes",
            )

        # 4) Executable magic bytes
        if _is_executable_magic(content):
            return ScanResult(
                status=ScanStatus.SUSPICIOUS,
                scan_id=str(uuid.uuid4()),
                reason="executable magic bytes detected",
            )

        return ScanResult(
            status=ScanStatus.CLEAN,
            scan_id=str(uuid.uuid4()),
            reason=None,
        )
