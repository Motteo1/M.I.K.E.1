"""Lightweight text-file helpers for the knowledge bank parsers.

ARCHITECTURE.md §2.7 / §4.6: plain-text ingestion (md/txt/epub-as-text).
"""

from __future__ import annotations

from typing import Final

# Common text encodings we tolerate, in priority order.
_ENCODINGS: Final[list[str]] = ["utf-8", "latin-1", "cp1252", "iso-8859-1"]


def detect_encoding(file_bytes: bytes, /) -> str:
    """Return the most likely encoding for *file_bytes*.

    Tries to decode as UTF-8 first; falls back to latin-1 (which never
    fails) so callers always get a usable string.
    """
    if not file_bytes:
        return "utf-8"

    for enc in _ENCODINGS:
        try:
            file_bytes.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue

    # Fallback: latin-1 never raises on arbitrary bytes.
    return "latin-1"


def decode_text(file_bytes: bytes, /) -> str:
    """Decode *file_bytes* to a string using best-effort encoding detection."""
    enc = detect_encoding(file_bytes)
    return file_bytes.decode(enc, errors="replace")
