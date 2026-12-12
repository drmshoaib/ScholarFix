"""Tests for PDF, DOCX and LaTeX extraction and the extraction-quality rating."""

from __future__ import annotations

import pytest
import synthetic_docs

from parsers import ExtractedDocument, extract_document, extract_document_with_quality
from parsers.quality import FAIR, GOOD, POOR, ExtractionQuality, assess_docx, text_signals
from parsers.text_cleanup import join_hyphenated_lines, normalise_characters, to_superscript

pytest.importorskip("fitz")
pytest.importorskip("reportlab")


# ---------------------------------------------------------------------------
# Character and line clean-up
# ---------------------------------------------------------------------------


def test_ligatures_and_invisible_characters_are_normalised() -> None:
    assert normalise_characters("eﬃcient ﬁeld of­ten​") == (
        "efficient field often"
    )


def test_superscripts_convert_only_numbers_and_signs() -> None:
    assert to_superscript("1,2") == "¹,²"
    assert to_superscript("3–5") == "³–⁵"
    assert to_superscript("-1") == "⁻¹"
    assert to_superscript("th") is None
    assert to_superscript("a") is None


def test_hyphenated_words_are_rejoined() -> None:
    lines = [
        "the experi-",
        "ment was repeated with a two-",
        "dimensional model, a two dimensional grid and a",
        "time-",
        "dependent forcing; time dependent terms were",
        "Smith-",
        "Jones wrote it.",
    ]

    joined = join_hyphenated_lines(lines)

    assert joined[0] == "the experiment"
    assert joined[1] == "was repeated with a two-dimensional"
    assert joined[3] == "time-dependent"
    # A capitalised continuation is a name or a new sentence, not a broken word.
    assert joined[5] == "Smith-"


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


def test_two_column_pdf_is_read_column_by_column() -> None:
    document = extract_document_with_quality("paper.pdf", synthetic_docs.two_column_pdf())
    text = document.raw_text

    # The full-width title and abstract come first.
    assert text.startswith("Mixing times in a synthetic estuary")
    assert text.index("Abstract.") < text.index("Part 1 of page 1")
    # Left column (parts 1-4 on the first page) before the right column (parts 5-8).
    order = [text.index(f"Part {part} of page 1.") for part in range(1, 9)]
    assert order == sorted(order)
    assert text.index("Part 8 of page 1.") < text.index("Part 1 of page 2.")
    assert document.quality.level == GOOD
    assert document.quality.metrics["two_column_pages"] == 3


def test_pdf_running_lines_stamps_and_page_numbers_are_removed() -> None:
    text, _check = extract_document("paper.pdf", synthetic_docs.two_column_pdf())

    assert "Journal of Synthetic Estuaries" not in text
    assert "preprint:2601" not in text
    assert not any(line.strip() in {"1", "2", "3"} for line in text.splitlines())


def test_pdf_keeps_superscript_citations_and_rejoins_hyphenation() -> None:
    text, _check = extract_document("paper.pdf", synthetic_docs.two_column_pdf())

    assert "as reported previously¹,²" in text
    assert "measurements" in text
    assert "measure-" not in text


def test_image_only_pdf_is_rated_poor() -> None:
    document = extract_document_with_quality("scan.pdf", synthetic_docs.image_only_pdf())

    assert document.raw_text == ""
    assert document.quality.level == POOR
    assert any("scanned" in reason for reason in document.quality.reasons)


def test_extract_document_keeps_its_two_value_return() -> None:
    data = synthetic_docs.two_column_pdf(pages=1)

    result = extract_document("paper.pdf", data)
    with_quality = extract_document_with_quality("paper.pdf", data)

    assert isinstance(result, tuple) and len(result) == 2
    assert isinstance(with_quality, ExtractedDocument)
    raw_text, check_text, quality = with_quality
    assert (raw_text, check_text) == result
    assert with_quality.source_kind == "pdf" and quality.source == "pdf"


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------


def test_docx_reads_equations_tables_superscripts_and_footnotes() -> None:
    pytest.importorskip("docx")
    document = extract_document_with_quality("paper.docx", synthetic_docs.docx_with_features())
    text = document.raw_text

    assert "Mixing was measured before¹,² over an area of 4 m²" in text
    assert "where [equation] is the mixing time." in text
    assert "[equation] (1)" in text
    assert "Footnote 1: Measured at high tide." in text
    assert "Site | Salinity | Depth" in text
    assert "Kept text." in text and "Deleted words" not in text
    # Each Word paragraph is its own paragraph of text.
    assert "\n\n[1] A. Author" in text
    assert document.quality.level == GOOD


def test_empty_docx_is_rated_poor() -> None:
    pytest.importorskip("docx")
    document = extract_document_with_quality(
        "empty.docx", synthetic_docs.docx_from_paragraphs([])
    )

    assert document.raw_text == ""
    assert document.quality.level == POOR


# ---------------------------------------------------------------------------
# LaTeX
# ---------------------------------------------------------------------------

LATEX = r"""
\documentclass{article}
\newcommand{\ours}{SwiftMix}
\def\eg{e.g.\ }
\title{A \ours{} study}
\author{J. M\"uller \and A. Garc\'ia}
\begin{document}
\maketitle
\begin{abstract}
We study mixing with \ours.
\end{abstract}
\section{Introduction}
We use \ours{} and \ours\ here, \eg in winter. % \cite{ghost}
\input{sections/methods}
\iffalse Hidden draft text. \fi
\begin{figure}\includegraphics[width=3cm]{a.png}\caption{A caption.}\label{fig:a}\end{figure}
\bibliographystyle{plain}
\begin{thebibliography}{9}
\bibitem{x} A. Author, A synthetic title, 2020.
\bibitem[B(2019)]{y} B. M\"uller, Another title, 2019.
\end{thebibliography}
\appendix
\section{Proof}
Proof text with $\alpha$ and 50\% of cases.
\end{document}
"""


def test_latex_expands_macros_and_labels_appendices() -> None:
    document = extract_document_with_quality("paper.tex", LATEX.encode())
    text = document.raw_text

    assert "We use SwiftMix and SwiftMix here, e.g." in text
    assert "A SwiftMix study" in text
    assert "ABSTRACT" in text
    assert "APPENDIX A: PROOF" in text
    assert "50% of cases" in text
    assert "ghost" not in text and "Hidden draft" not in text
    assert "g r a p h i c s" not in text and "plain" not in text
    assert document.check_text == LATEX


def test_latex_bibliography_moves_to_the_end_under_a_heading() -> None:
    text, _source = extract_document("paper.tex", LATEX.encode())

    references = text.index("References")
    assert references > text.index("APPENDIX A")
    assert "A. Author, A synthetic title, 2020." in text[references:]
    assert "x A. Author" not in text


def test_latex_missing_inputs_lower_the_rating() -> None:
    document = extract_document_with_quality("paper.tex", LATEX.encode())

    assert document.quality.level == FAIR
    assert "sections/methods.tex" in document.quality.reasons[0]


@pytest.mark.parametrize(
    "source",
    [
        r"\section{A} text { unbalanced \begin{itemize} \item x",
        r"text } extra }} \end{document} more",
        "{" * 3000 + "deeply nested",
        r"\begin{document}" + r"\begin{itemize}" * 600,
        "",
        r"\verb|x",
        "\\",
    ],
)
def test_malformed_latex_never_raises(source: str) -> None:
    document = extract_document_with_quality("broken.tex", source.encode())

    assert isinstance(document.raw_text, str)
    assert document.quality.level in (GOOD, FAIR, POOR)


def test_latex_with_invalid_utf8_is_decoded_and_flagged() -> None:
    document = extract_document_with_quality("latin.tex", "Caf\xe9 society.".encode("cp1252"))

    assert "Café society." in document.raw_text
    assert document.quality.level == FAIR


# ---------------------------------------------------------------------------
# Quality signals
# ---------------------------------------------------------------------------

CLEAN = (
    "We estimate vertical mixing times in a stratified estuary using a two-layer box model "
    "calibrated against salinity profiles. The inferred mixing time is shorter in winter. "
) * 20


def test_clean_prose_is_good() -> None:
    quality = assess_docx(CLEAN)

    assert quality.level == GOOD and quality.reasons == ()


def test_lost_ligatures_are_detected() -> None:
    broken = CLEAN + "The de ned quantity is signi cant and the e cient method is speci c. " * 3

    quality = assess_docx(broken)

    assert quality.level in (FAIR, POOR)
    assert "de ned" in " ".join(quality.reasons)


def test_encoding_garbage_is_poor() -> None:
    quality = assess_docx(CLEAN[:400] + "�" * 40 + "" * 40)

    assert quality.level == POOR


def test_letter_spaced_and_fragmented_text() -> None:
    spaced = CLEAN + " A B S T R A C T. R E S U L T S. M E T H O D S. "
    fragments = " ".join("t h e m o d e l w o r k s".split() * 30)

    assert assess_docx(spaced).level == FAIR
    assert assess_docx(fragments).level == POOR
    assert text_signals(fragments)["single_letter_share"] > 0.5


def test_quality_round_trips_through_a_dictionary() -> None:
    quality = ExtractionQuality(level=FAIR, reasons=("A reason.",), source="pdf", metrics={"a": 1})

    assert ExtractionQuality.from_dict(quality.to_dict()) == quality
    assert ExtractionQuality.from_dict(None).level == GOOD
    assert ExtractionQuality.from_dict({"level": "nonsense"}).level == GOOD
