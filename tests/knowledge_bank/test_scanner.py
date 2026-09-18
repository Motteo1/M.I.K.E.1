"""Unit tests for MalwareScanner fallback rules (ARCHITECTURE.md §4.6)."""

from __future__ import annotations

import uuid

import pytest

from services.knowledge_bank.scanners.models import ScanResult, ScanStatus
from services.knowledge_bank.scanners.scanner import (
    MalwareScanner,
    _extension_from_filename,
    _is_executable_magic,
)


@pytest.fixture()
def scanner() -> MalwareScanner:
    return MalwareScanner()


def _scan(
    scanner: MalwareScanner, content: bytes, filename: str, file_type: str | None = None
) -> ScanResult:
    return scanner.scan(content, filename=filename, file_type=file_type)


class TestHelpers:
    def test_extension_from_filename(self) -> None:
        assert _extension_from_filename("a/b/c.PDF") == "pdf"
        assert _extension_from_filename("noext") == ""
        assert _extension_from_filename("trailing.") == ""

    def test_executable_magic_detected(self) -> None:
        assert _is_executable_magic(b"\x7fELFrest")
        assert _is_executable_magic(b"MZ-payload")
        assert not _is_executable_magic(b"%PDF-1.4 ...")

    def test_custom_size_limits(self) -> None:
        s = MalwareScanner(max_bytes_total=50, max_bytes_pdf=20, max_bytes_image=10)
        assert s.max_bytes_total == 50
        assert s.max_bytes_pdf == 20
        assert s.max_bytes_image == 10


class TestCleanPaths:
    def test_clean_text(self, scanner: MalwareScanner) -> None:
        result = _scan(scanner, b"hello", "note.txt")
        assert result.status == ScanStatus.CLEAN
        assert result.reason is None
        uuid.UUID(result.scan_id)  # valid UUID

    def test_all_allowed_extensions(self, scanner: MalwareScanner) -> None:
        for ext in ("md", "txt", "pdf", "docx", "png", "jpg", "jpeg", "gif", "mp3", "wav", "epub"):
            result = _scan(scanner, b"x", f"f.{ext}")
            assert result.status == ScanStatus.CLEAN, f".{ext} should be allowed"

    def test_no_extension_clean(self, scanner: MalwareScanner) -> None:
        result = _scan(scanner, b"data", "README")
        assert result.status == ScanStatus.CLEAN


class TestSuspiciousPaths:
    def test_unsupported_extension(self, scanner: MalwareScanner) -> None:
        result = _scan(scanner, b"x", "evil.sh")
        assert result.status == ScanStatus.SUSPICIOUS
        assert "unsupported extension" in (result.reason or "")

    def test_elf_magic(self, scanner: MalwareScanner) -> None:
        result = _scan(scanner, b"\x7fELF" + b"0" * 20, "innocent.pdf")
        assert result.status == ScanStatus.SUSPICIOUS
        assert "executable magic bytes" in (result.reason or "")

    def test_mz_magic(self, scanner: MalwareScanner) -> None:
        result = _scan(scanner, b"MZ\x90\x00", "doc.docx")
        assert result.status == ScanStatus.SUSPICIOUS

    def test_macho_magic(self, scanner: MalwareScanner) -> None:
        result = _scan(scanner, b"\xca\xfe\xba\xbe", "app.pdf")
        assert result.status == ScanStatus.SUSPICIOUS

    def test_total_size_limit(self) -> None:
        s = MalwareScanner(max_bytes_total=8)
        result = _scan(s, b"x" * 9, "big.txt")
        assert result.status == ScanStatus.SUSPICIOUS
        assert "exceeds max total size" in (result.reason or "")

    def test_pdf_size_limit(self) -> None:
        s = MalwareScanner(max_bytes_pdf=8)
        result = _scan(s, b"x" * 9, "big.pdf", file_type="pdf")
        assert result.status == ScanStatus.SUSPICIOUS
        assert "PDF exceeds max size" in (result.reason or "")

    def test_pdf_size_limit_by_extension_only(self) -> None:
        s = MalwareScanner(max_bytes_pdf=8)
        result = _scan(s, b"x" * 9, "big.pdf")
        assert result.status == ScanStatus.SUSPICIOUS

    def test_image_size_limit(self) -> None:
        s = MalwareScanner(max_bytes_image=8)
        result = _scan(s, b"x" * 9, "big.png", file_type="png")
        assert result.status == ScanStatus.SUSPICIOUS
        assert "image exceeds max size" in (result.reason or "")

    def test_image_size_limit_by_file_type_only(self) -> None:
        s = MalwareScanner(max_bytes_image=8)
        result = _scan(s, b"x" * 9, "weirdname", file_type="jpg")
        assert result.status == ScanStatus.SUSPICIOUS


class TestScanStatusModel:
    def test_status_constants(self) -> None:
        assert ScanStatus.CLEAN == "clean"
        assert ScanStatus.SUSPICIOUS == "suspicious"
        assert ScanStatus.SKIPPED == "skipped"
