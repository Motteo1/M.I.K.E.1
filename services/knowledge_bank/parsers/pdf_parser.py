"""PDF text extraction via pypdf (the maintained PyPDF2 successor).

ARCHITECTURE.md §4.6 / §2.7: PDF parsing for knowledge-bank ingestion.
Max PDF size 50 MB (enforced by scanner); OCR fallback handled separately.
"""

from __future__ import annotations

import io
from typing import Final

from pypdf import PdfReader
from pypdf.errors import PdfReadError

MAX_PDF_BYTES: Final[int] = 50 * 1024 * 1024  # 50 MB per ARCHITECTURE.md


def extract_text_from_pdf(file_bytes: bytes, /) -> str:
    """Extract concatenated text from a PDF byte stream.

    Args:
        file_bytes: Raw bytes of the PDF file.

    Returns:
        Extracted text (may be empty if PDF has no text layer).

    Raises:
        ValueError: If ``file_bytes`` is empty.
        RuntimeError: If the PDF cannot be parsed (corrupt / not a PDF).
    """
    if not file_bytes:
        raise ValueError("empty file bytes")

    if len(file_bytes) > MAX_PDF_BYTES:
        raise ValueError(f"PDF exceeds max size {MAX_PDF_BYTES} bytes")

    try:
        reader = PdfReader(io.BytesIO(file_bytes), strict=False)
    except PdfReadError as exc:
        raise RuntimeError("failed to parse PDF") from exc

    pages_text: list[str] = []
    for page in reader.pages:
        try:
            page_text = page.extract_text()
        except Exception:
            page_text = ""
        if page_text:
            pages_text.append(page_text)

    return "\n".join(pages_text)
