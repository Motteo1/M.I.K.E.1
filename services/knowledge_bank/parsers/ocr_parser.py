"""OCR text extraction via pytesseract + Pillow.

ARCHITECTURE.md §4.6: OCR fallback for images/PDFs.
Gracefully degrades when the tesseract system binary is unavailable:
  - is_ocr_available() returns False
  - extract_text_from_image returns OcrResult with empty text + ocr_applied=False
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Final

from PIL import Image

OCR_TIMEOUT_SECONDS: Final[float] = 120.0  # ARCHITECTURE.md OCR timeout


@dataclass(frozen=True)
class OcrResult:
    """Result of an OCR pass on an image."""

    text: str
    ocr_applied: bool
    error: str | None = None
    engine_name: str = "fallback"


class OcrEngine:
    """Thin wrapper around pytesseract when available."""

    def __init__(self, timeout: float = OCR_TIMEOUT_SECONDS) -> None:
        self._timeout = timeout
        self._engine_name = self._detect_engine()

    @property
    def engine_name(self) -> str:
        return self._engine_name

    @staticmethod
    def _detect_engine() -> str:
        try:
            import pytesseract

            if pytesseract.get_tesseract_version() is not None:
                return "tesseract"
        except Exception:  # nosec B110 - probe: pytesseract raises EnvironmentError subclasses when tesseract is absent; must fall through to fallback
            # Probe only: pytesseract raises EnvironmentError subclasses (not
            # ImportError) when the tesseract binary is absent. OCR is strictly
            # optional, so any probe failure must fall through to fallback.
            pass
        return "fallback"

    def extract(self, image: Image.Image, /) -> OcrResult:
        if self._engine_name != "tesseract":
            return OcrResult(text="", ocr_applied=False, engine_name=self._engine_name)

        try:
            import pytesseract

            text = pytesseract.image_to_string(image, timeout=int(self._timeout))
            return OcrResult(text=text, ocr_applied=True, engine_name=self._engine_name)
        except Exception as exc:
            return OcrResult(
                text="",
                ocr_applied=False,
                error=str(exc),
                engine_name=self._engine_name,
            )


def is_ocr_available() -> bool:
    """Return True if the tesseract binary is reachable via pytesseract."""
    try:
        import pytesseract

        return pytesseract.get_tesseract_version() is not None
    except Exception:
        # Probe only (see _detect_engine): never let optional-dep failure raise.
        return False


def extract_text_from_image(
    file_bytes: bytes,
    /,
    ocr_engine: OcrEngine | None = None,
) -> OcrResult:
    """Extract text from an image (PNG/JPEG/etc.) via OCR.

    Args:
        file_bytes: Raw image bytes.
        ocr_engine: Optional pre-built engine; if None, one is created.

    Returns:
        OcrResult.  If OCR is unavailable the text will be empty and
        ``ocr_applied`` will be False.
    """
    engine = ocr_engine or OcrEngine()
    try:
        # Annotate as the base Image type: ImageFile.load is untyped in some
        # Pillow releases while Image.Image.load is typed, and the file
        # subclass inherits the same behavior.
        img: Image.Image = Image.open(io.BytesIO(file_bytes))
        img.load()
    except Exception as exc:
        return OcrResult(text="", ocr_applied=False, error=str(exc), engine_name=engine.engine_name)

    # Only attempt OCR on images that plausibly contain text.
    if img.width < 4 or img.height < 4:
        return OcrResult(text="", ocr_applied=False, engine_name=engine.engine_name)

    return engine.extract(img)
