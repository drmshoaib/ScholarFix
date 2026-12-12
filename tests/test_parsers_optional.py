"""Optional parser smoke tests."""

from __future__ import annotations

from io import BytesIO

import pytest


def test_tex_parser_extracts_plain_text(tex_upload: BytesIO) -> None:
    pytest.importorskip("pylatexenc")
    from parsers.tex_parser import extract_tex_text

    text = extract_tex_text(tex_upload)

    assert "abstract" in text.lower()
    assert "notation score" in text


def test_tex_checks_read_raw_source(tex_upload: BytesIO) -> None:
    pytest.importorskip("pylatexenc")
    from feedback.citation_checker import analyse_citations
    from feedback.math_checker import check_math_definitions
    from parsers import extract_document

    display_text, check_text = extract_document("paper.tex", tex_upload.getvalue())

    assert "smith2024" not in display_text
    assert "smith2024" in analyse_citations(check_text).latex_keys
    assert check_math_definitions(check_text) != ["No math expressions detected."]


def test_extract_document_rejects_unknown_type() -> None:
    from parsers import extract_document

    with pytest.raises(ValueError):
        extract_document("notes.txt", b"plain text")


def test_docx_parser_extracts_paragraph_text() -> None:
    pytest.importorskip("docx")
    from docx import Document

    from parsers.docx_parser import extract_docx_text

    buffer = BytesIO()
    doc = Document()
    doc.add_paragraph("First paragraph.")
    doc.add_paragraph("Second paragraph.")
    doc.save(buffer)
    buffer.seek(0)

    text = extract_docx_text(buffer)

    assert "First paragraph." in text
    assert "Second paragraph." in text


def test_pdf_report_generation_smoke() -> None:
    pytest.importorskip("reportlab")
    from feedback.findings import Finding, Quote
    from reports.pdf_generator import generate_clean_rewrite_pdf, generate_report_pdf

    findings = [
        Finding(
            severity="high",
            category="Citations",
            title="Citations with no <matching> reference",
            detail="Cited but not in the reference list: [4] & [5].",
            quotes=(Quote(text="A quoted <sentence>.", location="Introduction"),),
            suggestion="Add the missing references.",
        )
    ]
    report = generate_report_pdf("paper & draft.pdf", findings, ["Summary line."], "Rewrite.")

    assert report.startswith(b"%PDF")
    assert generate_report_pdf("empty.pdf", []).startswith(b"%PDF")
    assert generate_clean_rewrite_pdf("Improved <text> & more.").startswith(b"%PDF")
