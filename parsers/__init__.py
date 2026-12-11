"""Document parsers for PDF, DOCX, and LaTeX uploads."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path


def extract_document(name: str, data: bytes) -> tuple[str, str]:
    """Extract text from an uploaded document.

    Returns ``(display_text, check_text)``. ``display_text`` is the plain text
    shown to the user and sent for rewriting. ``check_text`` is what the math
    and citation checks should read: for LaTeX it is the raw source, because
    plain-text conversion removes ``\\cite`` keys and math delimiters.
    """
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        from parsers.pdf_parser import extract_pdf_text

        text = extract_pdf_text(BytesIO(data))
        return text, text
    if suffix == ".docx":
        from parsers.docx_parser import extract_docx_text

        text = extract_docx_text(BytesIO(data))
        return text, text
    if suffix == ".tex":
        from parsers.tex_parser import extract_tex_text

        source = data.decode("utf-8", errors="replace")
        return extract_tex_text(BytesIO(data)), source
    raise ValueError("Unsupported file type.")
