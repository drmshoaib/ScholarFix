"""Document parsers for PDF, DOCX, and LaTeX uploads."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import NamedTuple

from parsers.limits import DocumentTooLarge, check_text_length
from parsers.quality import ExtractionQuality

__all__ = [
    "DocumentTooLarge",
    "ExtractedDocument",
    "extract_document",
    "extract_document_with_quality",
    "source_kind",
]

SOURCE_KINDS = {".pdf": "pdf", ".docx": "docx", ".tex": "tex"}


class ExtractedDocument(NamedTuple):
    """Text extracted from an upload, with a rating of how far it can be trusted."""

    raw_text: str
    check_text: str
    quality: ExtractionQuality

    @property
    def source_kind(self) -> str:
        """``"pdf"``, ``"docx"`` or ``"tex"``."""
        return self.quality.source


def source_kind(name: str) -> str:
    """``"pdf"``, ``"docx"`` or ``"tex"`` for a file name; raises ``ValueError`` otherwise."""
    kind = SOURCE_KINDS.get(Path(name).suffix.lower())
    if kind is None:
        raise ValueError("Unsupported file type.")
    return kind


def extract_document_with_quality(name: str, data: bytes) -> ExtractedDocument:
    """Extract text from an upload and rate the extraction.

    ``raw_text`` is the plain text shown to the user and sent for rewriting.
    ``check_text`` is what the math and citation checks should read: for
    LaTeX it is the raw source, because plain-text conversion removes
    ``\\cite`` keys and math delimiters. ``quality`` says whether findings
    drawn from the text can be presented without a caveat.

    Raises ``DocumentTooLarge`` when the file is over one of the limits in
    ``parsers.limits``: too many pages, too much text, or a Word file that
    unpacks to too much. Each limit is checked before or while the file is read.
    """
    kind = source_kind(name)
    if kind == "pdf":
        from parsers.pdf_parser import extract_pdf
        from parsers.quality import assess_pdf

        extraction = extract_pdf(data)
        check_text_length(len(extraction.text))
        quality = assess_pdf(extraction.text, extraction.pages, extraction.repeated_lines_removed)
        return ExtractedDocument(extraction.text, extraction.text, quality)
    if kind == "docx":
        from parsers.docx_parser import extract_docx
        from parsers.quality import assess_docx

        text = extract_docx(BytesIO(data)).text
        check_text_length(len(text))
        return ExtractedDocument(text, text, assess_docx(text))

    from parsers.limits import check_latex_source
    from parsers.quality import assess_tex
    from parsers.tex_parser import decode_source, extract_tex

    check_latex_source(data)
    source, decoding_problems = decode_source(data)
    extraction = extract_tex(source)
    check_text_length(len(extraction.text))
    quality = assess_tex(
        extraction.text,
        missing_inputs=extraction.missing_inputs,
        used_fallback=extraction.used_fallback,
        decoding_problems=decoding_problems,
    )
    return ExtractedDocument(extraction.text, source, quality)


def extract_document(name: str, data: bytes) -> tuple[str, str]:
    """Extract text from an uploaded document.

    Returns ``(display_text, check_text)``. ``display_text`` is the plain text
    shown to the user and sent for rewriting. ``check_text`` is what the math
    and citation checks should read: for LaTeX it is the raw source, because
    plain-text conversion removes ``\\cite`` keys and math delimiters.
    """
    document = extract_document_with_quality(name, data)
    return document.raw_text, document.check_text
