"""Empty, scanned-like, malformed and very large inputs, and a timing check.

The timing test runs the whole offline pipeline (extraction, citations,
mathematics, journal measurements, findings and integrity checks) on a
synthetic 60-page manuscript of about 31,000 words. On the development
machine this takes about 0.6 s for a PDF, 0.4 s for Word and 1.2 s for
LaTeX; the bound below is generous so that slow CI machines do not fail.
"""

from __future__ import annotations

import time

import pytest
import synthetic_docs

from feedback.citation_checker import analyse_citations
from feedback.findings import build_findings
from feedback.journal_checker import manuscript_facts
from feedback.math_checker import check_math_definitions
from parsers import extract_document_with_quality
from utils.sections import extract_section


def _pipeline(name: str, data: bytes):
    document = extract_document_with_quality(name, data)
    report = analyse_citations(document.check_text)
    math_issues = check_math_definitions(document.check_text)
    facts = manuscript_facts(
        document.raw_text, report, source=document.check_text if name.endswith(".tex") else ""
    )
    findings = build_findings(
        document.raw_text,
        report,
        math_issues,
        check_text=document.check_text,
        source_kind=document.source_kind,
        quality=document.quality,
    )
    return document, facts, findings


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("empty.tex", b""),
        ("blank.tex", b"   \n\n  "),
        ("empty-document.tex", b"\\documentclass{article}\\begin{document}\\end{document}"),
        ("empty.docx", synthetic_docs.docx_from_paragraphs([])),
    ],
)
def test_empty_documents_give_a_poor_rating_and_no_crash(name: str, data: bytes) -> None:
    document, _facts, findings = _pipeline(name, data)

    assert document.quality.level == "poor"
    assert findings[0].category == "Reading the file"


def test_scanned_pdf_gives_one_clear_finding() -> None:
    document, _facts, findings = _pipeline("scan.pdf", synthetic_docs.image_only_pdf())

    assert document.quality.level == "poor"
    assert [finding.category for finding in findings] == ["Reading the file"]
    assert "Word or LaTeX" in findings[0].suggestion


@pytest.mark.parametrize(
    "text",
    [
        "word " * 60_000,
        "[" * 20_000 + "]" * 20_000,
        "[1, " * 10_000,
        "(Smith and Jones, " * 5_000,
        "Smith Jones Brown " * 10_000 + "(2020)",
        "Figure 1, 2, 3, " * 10_000,
        "doi:10.1234/" + "a" * 100_000,
        "x = y (1)\n" * 20_000,
        "\\ref{" * 10_000 + "}" * 10_000,
        "\n" * 200_000,
    ],
    ids=[
        "one-long-line",
        "brackets",
        "open-citations",
        "open-parentheses",
        "capitalised-words",
        "figure-lists",
        "long-doi",
        "equation-tags",
        "latex-refs",
        "newlines",
    ],
)
def test_pathological_text_is_handled_quickly(text: str) -> None:
    started = time.perf_counter()
    report = analyse_citations(text)
    manuscript_facts(text, report)
    for kind in ("pdf", "docx", "tex"):
        build_findings(text, report, [], check_text=text, source_kind=kind)

    assert time.perf_counter() - started < 20


def test_sixty_page_manuscript_runs_in_seconds() -> None:
    text = synthetic_docs.large_manuscript(pages=60)
    inputs = {
        "long.pdf": synthetic_docs.large_pdf(text),
        "long.docx": synthetic_docs.docx_from_paragraphs(text.split("\n\n")),
        "long.tex": (
            "\\documentclass{article}\\begin{document}\n"
            + text.replace("%", "\\%")
            + "\n\\end{document}\n"
        ).encode(),
    }

    for name, data in inputs.items():
        started = time.perf_counter()
        document, facts, findings = _pipeline(name, data)
        elapsed = time.perf_counter() - started

        assert elapsed < 30, f"{name} took {elapsed:.1f} s"
        assert document.quality.level == "good"
        assert facts.main_text_words > 25_000
        # The synthetic text never mentions odd-numbered figures or most tables. The LaTeX
        # version has no \label commands, so its figure checks have nothing to compare.
        expected = set() if name.endswith(".tex") else {"Figures and tables"}
        assert {finding.category for finding in findings} == expected


def test_abstract_ends_at_a_numbered_heading_with_an_unusual_name() -> None:
    text = (
        "Abstract\nWe study mixing in a synthetic estuary.\n\n1 Seasonal mixing\n"
        + "Body text. " * 400
        + "\n\nIV. RESULTS OF THE SURVEY\nMore.\n"
    )

    abstract, found = extract_section(text, "abstract")

    assert found
    assert abstract == "We study mixing in a synthetic estuary."
    assert not [
        finding
        for finding in build_findings(text, analyse_citations(text))
        if finding.title.startswith("The abstract is")
    ]


def test_numbered_list_in_an_abstract_does_not_end_it() -> None:
    text = (
        "Abstract\nWe make two points:\n1. Mixing is fast.\n2. Storms matter.\n\nIntroduction\nX."
    )

    abstract, _found = extract_section(text, "abstract")

    assert abstract.endswith("Storms matter.")


def test_word_line_breaks_are_kept() -> None:
    data = synthetic_docs.docx_from_paragraphs(["Abstract\nWe study mixing.", "Next paragraph."])

    document = extract_document_with_quality("breaks.docx", data)

    assert document.raw_text == "Abstract\nWe study mixing.\n\nNext paragraph."
