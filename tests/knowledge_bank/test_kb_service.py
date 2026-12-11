"""P2-T06 test package — Knowledge Bank Service (tests FIRST)."""

from __future__ import annotations

import io

import pytest

from services.knowledge_bank.domain_router import DomainRouter
from services.knowledge_bank.parsers.docx_parser import extract_text_from_docx
from services.knowledge_bank.parsers.ocr_parser import (
    OcrEngine,
    extract_text_from_image,
    is_ocr_available,
)
from services.knowledge_bank.parsers.pdf_parser import extract_text_from_pdf
from services.knowledge_bank.scanners import MalwareScanner
from services.knowledge_bank.scanners.models import ScanStatus  # noqa: F401
from services.knowledge_bank.staging import (
    KBStageManager,
)
from tests.knowledge_bank.fake_pdf import HANDCRAFTED_PDF_BYTES

# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def domain_router() -> DomainRouter:
    return DomainRouter(system_domains=("Inbox", "Archive"))


@pytest.fixture
def ocr_engine() -> OcrEngine:
    return OcrEngine()


@pytest.fixture
def no_tesseract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a host without the tesseract binary (pytesseract raises
    ``TesseractNotFoundError``), whatever the real machine has installed."""
    import pytesseract

    def _missing() -> str:
        raise pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(pytesseract, "get_tesseract_version", _missing)


@pytest.fixture
def malware_scanner() -> MalwareScanner:
    return MalwareScanner()


@pytest.fixture
def stage_manager(tmp_path: str) -> KBStageManager:
    from pathlib import Path

    return KBStageManager(staging_root=Path(tmp_path))


@pytest.fixture
def sample_pdf_bytes() -> bytes:
    """Minimal valid PDF with one page of text."""
    return HANDCRAFTED_PDF_BYTES


# ── Domain Router Tests ───────────────────────────────────────────────────────


class TestDomainRouter:
    def test_classify_known_system_domain(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="Inbox note about tasks")
        assert result.domain_name == "Inbox"
        assert result.is_system is True

    def test_classify_known_user_domain(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="Project Alpha design doc")
        assert result.domain_name == "Projects"
        assert result.is_system is False

    def test_classify_health_topic(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(
            subject="Annual checkup results",
            content_hint="health checkup annual results",
        )
        assert result.domain_name == "Health"
        assert result.is_system is False

    def test_classify_reference_topic(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="API reference for FastAPI")
        assert result.domain_name == "Reference"
        assert result.is_system is False

    def test_classify_interest_topic(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="Interest: hiking trails")
        assert result.domain_name == "Interests"
        assert result.is_system is False

    def test_classify_auto_discovered(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="Auto-discovered snippet from email")
        assert result.domain_name == "Auto-Discovered"
        assert result.is_system is False

    def test_classify_uploads(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="Uploaded report Q3.pdf")
        assert result.domain_name == "Uploads"
        assert result.is_system is False

    def test_classify_unknown_defaults_to_inbox(self, domain_router: DomainRouter) -> None:
        result = domain_router.classify(subject="xyzzy unknown topic")
        assert result.domain_name == "Inbox"
        assert result.is_system is True


# ── PDF Parser Tests ──────────────────────────────────────────────────────────


class TestPdfParser:
    def test_extract_text_from_pdf_returns_content(self, sample_pdf_bytes: bytes) -> None:
        text = extract_text_from_pdf(sample_pdf_bytes)
        assert "Hello Knowledge Bank" in text

    def test_extract_text_from_pdf_empty_bytes(self) -> None:
        with pytest.raises((ValueError, RuntimeError)):
            extract_text_from_pdf(b"")

    def test_extract_text_from_pdf_not_a_pdf(self) -> None:
        with pytest.raises((ValueError, RuntimeError)):
            extract_text_from_pdf(b"this is not a pdf file content")


# ── DOCX Parser Tests ─────────────────────────────────────────────────────────


class TestDocxParser:
    def test_extract_text_from_docx_returns_content(self) -> None:
        buf = io.BytesIO()
        from docx import Document

        doc = Document()
        doc.add_paragraph("This is a knowledge docx file.")
        doc.save(buf)
        buf.seek(0)
        text = extract_text_from_docx(buf.getvalue())
        assert "knowledge docx file" in text

    def test_extract_text_from_docx_empty(self) -> None:
        from docx import Document

        buf = io.BytesIO()
        doc = Document()
        doc.save(buf)
        buf.seek(0)
        text = extract_text_from_docx(buf.getvalue())
        assert text.strip() == ""


# ── OCR Parser Tests ──────────────────────────────────────────────────────────


class TestOcrParser:
    def test_is_ocr_available_false_when_missing(self, no_tesseract: None) -> None:
        # Simulated, so the result does not depend on the host having the binary.
        assert is_ocr_available() is False
        assert OcrEngine().engine_name == "fallback"

    def test_is_ocr_available_true_when_binary_present(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import pytesseract

        monkeypatch.setattr(pytesseract, "get_tesseract_version", lambda: "5.3.0")
        assert is_ocr_available() is True
        assert OcrEngine().engine_name == "tesseract"

    def test_extract_text_from_image_skips_when_ocr_unavailable(
        self, no_tesseract: None
    ) -> None:
        ocr_engine = OcrEngine()
        # A tiny synthetic grayscale PNG (1x1 white pixel).
        from PIL import Image

        img = Image.new("L", (4, 4), color=255)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        result = extract_text_from_image(buf.getvalue(), ocr_engine=ocr_engine)
        assert result.text == ""
        # OCR engine may report an error for invalid images; only assert we got empty text.
        assert result.ocr_applied is False

    def test_ocr_engine_returns_engine_name(self, ocr_engine: OcrEngine) -> None:
        assert ocr_engine.engine_name in ("tesseract", "fallback")
