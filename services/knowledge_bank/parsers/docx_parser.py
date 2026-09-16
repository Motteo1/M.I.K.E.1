"""DOCX text extraction via python-docx.

ARCHITECTURE.md §2.7 / §4.6: DOCX parsing for knowledge-bank ingestion.
"""

from __future__ import annotations

import io
from typing import Final

from docx import Document
from docx.opc.exceptions import PackageNotFoundError

MAX_DOCX_BYTES: Final[int] = 50 * 1024 * 1024  # 50 MB


def extract_text_from_docx(file_bytes: bytes, /) -> str:
    """Extract concatenated paragraph text from a .docx byte stream.

    Args:
        file_bytes: Raw bytes of the .docx file (OPC package).

    Returns:
        Extracted text (may be empty for a blank document).

    Raises:
        ValueError: If ``file_bytes`` is empty.
        RuntimeError: If the file is not a valid .docx package.
    """
    if not file_bytes:
        raise ValueError("empty file bytes")

    if len(file_bytes) > MAX_DOCX_BYTES:
        raise ValueError(f"DOCX exceeds max size {MAX_DOCX_BYTES} bytes")

    try:
        doc = Document(io.BytesIO(file_bytes))
    except PackageNotFoundError as exc:
        raise RuntimeError("failed to parse DOCX") from exc

    paragraphs: list[str] = []
    for paragraph in doc.paragraphs:
        text = paragraph.text
        if text:
            paragraphs.append(text)

    return "\n".join(paragraphs)
