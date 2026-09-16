"""Generate a minimal valid PDF for parser tests.

Uses reportlab if available; otherwise falls back to a hand-crafted
PDF that PyPDF2 can still read.
"""

from __future__ import annotations

from typing import Final

# The PyPDF2 test helper builds a tiny but valid PDF by hand.
# This is intentionally dependency-light; reportlab is NOT required.

HANDCRAFTED_PDF_BYTES: Final[bytes] = b"""%PDF-1.4
1 0 obj
<< /Type /Catalog /Pages 2 0 R >>
endobj
2 0 obj
<< /Type /Pages /Kids [3 0 R] /Count 1 >>
endobj
3 0 obj
<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>
endobj
4 0 obj
<< /Length 44 >>
stream
BT /F1 12 Tf 100 700 Td (Hello Knowledge Bank) Tj ET
endstream
endobj
5 0 obj
<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>
endobj
xref
0 6
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000194 00000 n
0000000285 00000 n
trailer
<< /Size 6 /Root 1 0 R >>
startxref
384
%%EOF
"""
