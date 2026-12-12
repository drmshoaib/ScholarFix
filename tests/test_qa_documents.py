"""QA: empty, invalid, malformed, very large and oddly encoded documents.

Each upload goes through ``app.load_document`` (Streamlit bare mode), the checks and every
export, as it would in the app. A file that cannot be read must give the visitor a message,
never an exception.
"""

from __future__ import annotations

import io
import os
import tempfile
import time

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import pytest  # noqa: E402

import app  # noqa: E402
from feedback.citation_checker import analyse_citations  # noqa: E402
from feedback.findings import Finding, Quote, build_findings  # noqa: E402
from feedback.math_checker import check_math_definitions  # noqa: E402
from feedback.rewrite import RewriteItem  # noqa: E402
from parsers import extract_document  # noqa: E402
from reports.docx_generator import generate_tracked_changes_docx  # noqa: E402
from reports.pdf_generator import generate_clean_rewrite_pdf, generate_report_pdf  # noqa: E402
from reports.report_generator import generate_markdown_report  # noqa: E402


@pytest.fixture(autouse=True)
def session(tmp_path, monkeypatch):
    """A fresh document session; the report PDF is built without the 1.3 MB logo, for speed."""
    from reports import pdf_generator

    monkeypatch.setattr(pdf_generator, "ASSETS_DIR", tmp_path)
    app.init_session_state()


def docx_bytes(*paragraphs: str) -> bytes:
    from docx import Document

    buffer = io.BytesIO()
    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    document.save(buffer)
    return buffer.getvalue()


def blank_pdf() -> bytes:
    import fitz

    document = fitz.open()
    document.new_page()
    return document.tobytes()


def run_everything(name: str, data: bytes) -> str:
    """Extract, check and export a document; return the extracted text."""
    raw, check = extract_document(name, data)
    report = analyse_citations(check)
    findings = build_findings(raw.strip(), report, check_math_definitions(check))
    quoted = findings + [Finding("low", "Clarity", "Quote", quotes=(Quote(raw[:400], "Intro"),))]
    generate_report_pdf(name, quoted, report.summary, raw[:2_000])
    generate_markdown_report(name, quoted, report.summary, raw[:2_000])
    generate_clean_rewrite_pdf(raw[:2_000] or "-", title="Revised text")
    generate_tracked_changes_docx(
        "Revised text", [RewriteItem(raw[:500] or "a", (raw[:500] or "a") + " added")], [True]
    )
    return raw


# ---------------------------------------------------------------------------
# Empty and invalid files
# ---------------------------------------------------------------------------

EMPTY = {
    "empty.tex": b"",
    "whitespace.tex": b"  \n\n\t  \r\n",
    "comment-only.tex": b"% nothing but a comment\n",
    "empty.docx": None,  # built in the test: a valid Word file with no text
    "blank.pdf": None,  # built in the test: one blank page
}


@pytest.mark.parametrize("name", list(EMPTY))
def test_documents_without_text_are_refused_with_a_message(name: str) -> None:
    data = EMPTY[name]
    if name == "empty.docx":
        pytest.importorskip("docx")
        data = docx_bytes()
    elif name == "blank.pdf":
        pytest.importorskip("fitz")
        data = blank_pdf()

    assert app.load_document(name, data) is False
    assert not app.st.session_state.raw_text


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("empty.pdf", b""),
        ("empty.docx", b""),
        ("garbage.pdf", b"%PDF-1.7 this is not a PDF"),
        ("garbage.docx", b"PK\x03\x04 this is not a zip archive"),
        ("renamed.docx", b"%PDF-1.4\n%%EOF"),
        ("renamed.pdf", b"PK\x03\x04"),
        ("notes.txt", b"plain text"),
        ("no_extension", b"plain text"),
    ],
)
def test_unreadable_files_give_a_message_not_an_exception(name: str, data: bytes) -> None:
    assert app.load_document(name, data) is False


# ---------------------------------------------------------------------------
# Malformed LaTeX
# ---------------------------------------------------------------------------

MALFORMED_LATEX = {
    "unbalanced-braces": b"\\section{Intro \\textbf{bold text without end. More words [1].",
    "unclosed-environment": b"\\begin{itemize}\\item one\\item two\n\nText after it \\cite{a}.",
    "stray-end": b"Text \\end{document} more text \\end{itemize} and words.",
    "unclosed-math": b"We define $x_i as the score and \\(y without end. Results follow.",
    "only-preamble": b"\\documentclass{article}\\usepackage{amsmath}\\begin{document}",
    "deep-nesting": b"{" * 5_000 + b"x" + b"}" * 5_000,
    "verbatim-unclosed": b"\\begin{verbatim} raw text \\section{x} and on",
    "bad-macro": b"\\def\\x{\\x}\\x \\newcommand{\\y}{\\y}\\y Words here.",
    "control-characters": b"Text with \x00 nul, \x07 bell and \x1b escape [1].",
}


@pytest.mark.parametrize("name", list(MALFORMED_LATEX))
def test_malformed_latex_is_checked_or_refused_cleanly(name: str) -> None:
    pytest.importorskip("pylatexenc")
    data = MALFORMED_LATEX[name]

    loaded = app.load_document(f"{name}.tex", data)

    assert loaded in (True, False)
    if loaded:
        assert app.st.session_state.findings is not None
        run_everything(f"{name}.tex", data)


def test_bib_file_with_broken_entries_is_read_without_error() -> None:
    from bibtex.bib_matcher import parse_bibtex

    entries = parse_bibtex(
        "@article{good, title={Fine}, author={A. Smith}, year={2020}, journal={J}}\n"
        "@article{broken, title={No closing brace, author={B}\n"
        "@misc{, title={No key}}\n"
        "@article{quote, title=\"Unclosed quote, year=2020}\n"
        "@comment{ignored}\n"
        "@string{j = \"Journal\"}\n"
        "@article{last, title={Last}, year={2021}}\n"
    )

    keys = [entry.key for entry in entries]
    assert "good" in keys and "last" in keys


# ---------------------------------------------------------------------------
# Unusual encodings
# ---------------------------------------------------------------------------

ENCODED_LATEX = {
    "latin-1": "Caf\xe9, na\xefve r\xe9sum\xe9 and Gr\xfc\xdfe [1].".encode("latin-1"),
    "utf-16": "﻿Estuary mixing results \\cite{smith}. More text here.".encode("utf-16"),
    "utf-8-bom": "﻿Estuary mixing results [1].\n\nReferences\n[1] A. B. 2020.".encode(),
    "crlf": b"Estuary mixing.\r\n\r\nReferences\r\n[1] A. Smith. Tides. 2020.\r\n",
    "old-mac-cr": b"Estuary mixing.\rMore text [1].\r\rReferences\r[1] A. 2020.\r",
    "rtl-and-emoji": "مرحبا \U0001f600 ‮evil‬ text. ​".encode(),
    "cjk": "河口の混合について [1]。".encode(),
    "combining-marks": "Café and naïve authors (Müller, 2020).".encode(),
    "invalid-utf-8": b"Valid start \xff\xfe\xc3\x28 invalid bytes [1].",
}


@pytest.mark.parametrize("encoding", list(ENCODED_LATEX))
def test_unusual_encodings_go_through_checks_and_exports(encoding: str) -> None:
    pytest.importorskip("pylatexenc")
    pytest.importorskip("reportlab")
    pytest.importorskip("docx")

    raw = run_everything(f"{encoding}.tex", ENCODED_LATEX[encoding])

    assert raw.strip()
    # Bytes that are not UTF-8 are read as Windows-1252, so a Latin-1 file keeps its accents
    # (the earlier expectation of U+FFFD here assumed UTF-8 with replacement; see
    # docs/work/G-final-integration.md). Only bytes Windows-1252 leaves undefined become U+FFFD,
    # as test_bytes_that_are_not_utf8_are_read_as_windows_1252 checks.
    if encoding == "latin-1":
        assert "Café, naïve résumé and Grüße [1]." in raw
    if encoding == "invalid-utf-8":
        assert raw.startswith("Valid start ") and raw.endswith(" invalid bytes [1].")
    if encoding in {"utf-16", "utf-8-bom"}:
        assert raw.lstrip("\ufeff").startswith("Estuary mixing results")


@pytest.mark.parametrize(
    ("data", "expected", "guessed"),
    [
        ("Gr\xfc\xdfe".encode("latin-1"), "Grüße", True),
        # UTF-8 with one stray Latin-1 byte: both accents survive.
        ("Café ".encode() + b"na\xefve", "Café naïve", True),
        # 0x81 is undefined in Windows-1252, so it alone becomes U+FFFD.
        (b"before \x81 after", "before \ufffd after", True),
        ("Tides and mixing.".encode("utf-16"), "Tides and mixing.", False),
        ("Tides and mixing.".encode("utf-16-le"), "Tides and mixing.", False),
        ("\ufeffTides [1].".encode(), "Tides [1].", False),
        ("河口の混合".encode(), "河口の混合", False),
    ],
)
def test_bytes_that_are_not_utf8_are_read_as_windows_1252(
    data: bytes, expected: str, guessed: bool
) -> None:
    from parsers.text_cleanup import decode_text

    assert decode_text(data) == (expected, guessed)


def test_a_latin1_latex_file_is_marked_as_fair_quality() -> None:
    pytest.importorskip("pylatexenc")
    from parsers import extract_document_with_quality

    data = ("Caf\xe9 owners measured the tidal flux in every season [1]. " * 5).encode("latin-1")
    document = extract_document_with_quality("cafe.tex", data)

    assert "Café owners" in document.raw_text
    assert document.quality.level == "fair"
    assert any("UTF-8" in reason for reason in document.quality.reasons)


def test_unicode_word_document_goes_through_checks_and_exports() -> None:
    pytest.importorskip("docx")
    data = docx_bytes(
        "Gr\xfc\xdfe aus M\xfcnchen (M\xfcller, 2020).",
        "河口の混合 [1].",
        "مرحبا \U0001f600 zero​width.",
        "References",
        "[1] M\xfcller, A. Tides. 2020.",
    )

    raw = run_everything("unicode.docx", data)

    assert "M\xfcller" in raw


# ---------------------------------------------------------------------------
# Very large documents
# ---------------------------------------------------------------------------

PARAGRAPH = (
    "The estuary exchange was measured at three sites (Smith et al., 2020; Jones and Brown, "
    "2019). We define x_i as the salinity at site i, where the mean flux is F_s [3]. The "
    "results show that mixing increases with tidal range, as Garcia (2021) reported."
)


def test_a_long_thesis_in_word_is_read_and_checked() -> None:
    """About 4,000 paragraphs (600,000 characters, some 90,000 words)."""
    pytest.importorskip("docx")
    data = docx_bytes(
        "Abstract", PARAGRAPH, "Introduction", *([PARAGRAPH] * 4_000), "References",
        "[1] Smith, A. Tides. 2020.", "[2] Jones, B. Mixing. 2019.", "[3] Garcia, C. Flux. 2021.",
    )

    start = time.perf_counter()
    assert app.load_document("thesis.docx", data) is True
    elapsed = time.perf_counter() - start

    assert len(app.st.session_state.raw_text) > 500_000
    assert elapsed < 30


def test_an_upload_replaces_the_previous_document_completely() -> None:
    pytest.importorskip("pylatexenc")
    # Each document is over the 20-word minimum that app.load_document asks for.
    filler = (
        b" The tidal range sets the rate of mixing along the estuary in every season,"
        b" and the river flow sets how far the salt reaches."
    )
    assert app.load_document("first.tex", b"First manuscript text about tides [1]." + filler)
    app.st.session_state.rewrite_items = [RewriteItem("a", "b")]
    app.st.session_state.bib_text = "@article{x, title={T}}"

    assert app.load_document("second.tex", b"Second manuscript about rivers [2]." + filler)

    state = app.st.session_state
    assert "First" not in state.raw_text
    assert state.rewrite_items == [] and state.bib_text == ""


# ---------------------------------------------------------------------------
# Exports with awkward titles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("title", ["Results\x0c", "Intro\x00duction", "Tab\x0bbed"])
def test_word_export_accepts_control_characters_in_titles(title: str) -> None:
    """QA-1: the title is cleaned of XML-illegal characters like the body text."""
    pytest.importorskip("docx")

    data = generate_tracked_changes_docx(f"paper.tex: {title}", [RewriteItem("a b", "a c")], [True])

    assert data[:2] == b"PK"


@pytest.mark.parametrize("title", ["Results\x0c", "Intro\x00duction", "<b>Bold</b> & co"])
def test_pdf_and_markdown_exports_accept_awkward_titles(title: str) -> None:
    pytest.importorskip("reportlab")

    finding = Finding("low", "Clarity", title, detail=title, quotes=(Quote(title, title),))
    assert generate_report_pdf(title, [finding], [title], title).startswith(b"%PDF")
    assert generate_clean_rewrite_pdf(title, title=title).startswith(b"%PDF")
    assert title in generate_markdown_report(title, [finding])
