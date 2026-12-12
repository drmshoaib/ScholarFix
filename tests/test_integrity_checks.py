"""Integrity checks: figures, tables and equations; DOIs; duplicates; formatting; spelling.

Every check has a positive test (the problem is found) and a negative test
(similar text that is not a problem is left alone).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from feedback.citation_checker import analyse_citations, split_reference_list
from feedback.figure_checker import latex_findings, plain_text_findings
from feedback.findings import build_findings
from feedback.integrity import integrity_findings
from feedback.reference_integrity import (
    doi_problem,
    duplicate_findings_from_entries,
    formatting_findings,
    reference_integrity_findings,
)
from feedback.spelling_checker import spelling_findings
from parsers import extract_document_with_quality
from parsers.quality import ExtractionQuality

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _titles(findings) -> list[str]:
    return [finding.title for finding in findings]


# ---------------------------------------------------------------------------
# Figures and tables in extracted text
# ---------------------------------------------------------------------------


def test_figures_fixture_reports_exactly_the_deliberate_problems() -> None:
    text = (FIXTURES / "figures_manuscript.txt").read_text(encoding="utf-8")
    body, _ = split_reference_list(text)

    findings = plain_text_findings(body, "docx")

    assert _titles(findings) == [
        "Figure 3 is referred to, but no caption for it was found",
        "Figure 6 is referred to, but no caption for it was found",
        "Two different captions are numbered Figure 4",
        "Figure 4 is never referred to in the text",
        "Table 2 is never referred to in the text",
        "Equation (7) is referred to, but equations are numbered only up to (3)",
    ]
    by_title = {finding.title: finding for finding in findings}
    # A gap inside the caption numbering is clear evidence; a number past the last caption
    # may be a figure whose caption is part of an image.
    gap, beyond = (
        by_title[f"Figure {n} is referred to, but no caption for it was found"] for n in (3, 6)
    )
    assert (gap.confidence, beyond.confidence) == ("high", "medium")
    assert all(finding.severity != "high" for finding in findings)


def test_figures_in_other_works_and_supplements_are_ignored() -> None:
    text = (
        "Figure 1. Map.\n\nFigure 2. Profiles.\n\n"
        "Figures 1 and 2 show the data. As in Fig. 5 of Smith et al. (2020), and in "
        "[3, Fig. 8], the bias is small. Supplementary Figure 7 and Fig. S4 give detail; "
        "see also Extended Data Fig. 9 and their Figure 12.\n"
    )

    assert plain_text_findings(text, "docx") == []


def test_list_of_figures_is_not_a_set_of_captions_or_mentions() -> None:
    text = (
        "List of Figures\nFigure 1. Map ........ 2\nFigure 2. Profiles ........ 4\n"
        "Figure 3. Fluxes ........ 6\n\nFigure 1 shows the map and Figure 2 the profiles.\n\n"
        "Figure 1. Map of the site.\n\nFigure 2. Salinity profiles.\n"
    )

    assert plain_text_findings(text, "pdf") == []


def test_one_caption_is_too_little_evidence() -> None:
    text = "Figure 1. Map.\n\nFigures 1 and 4 show the site.\n"

    assert plain_text_findings(text, "docx") == []


def test_silent_gap_in_table_numbering() -> None:
    text = (
        "Tables 1, 2 and 4 list the data.\n\nTable 1. Sites.\n\nTable 2. Depths.\n\n"
        "Table 4. Fluxes.\n"
    )

    findings = plain_text_findings(text, "docx")

    assert _titles(findings) == ["Tables are numbered with a gap"]
    assert "Table 3" in findings[0].detail


def test_equation_references_need_clear_numbering() -> None:
    unclear = "The model (1) is fitted in step (2). See Eq. (9).\n"
    clear = "a = b (1)\n\nc = d (2)\n\ne = f (3)\n\nUsing Eqs. (2) and (3), and Eq. (4).\n"

    assert plain_text_findings(unclear, "docx") == []
    assert _titles(plain_text_findings(clear, "docx")) == [
        "Equation (4) is referred to, but equations are numbered only up to (3)"
    ]


def test_poor_extraction_skips_the_plain_text_figure_checks() -> None:
    text = "Figure 1. A.\n\nFigure 2. B.\n\nFigures 1, 2 and 3 show it.\n"
    poor = ExtractionQuality("poor", ("Most pages are images.",), "pdf", {})

    assert integrity_findings(text, source_kind="pdf")  # found with good extraction
    assert not [
        finding
        for finding in integrity_findings(text, source_kind="pdf", quality=poor)
        if finding.category == "Figures and tables"
    ]


# ---------------------------------------------------------------------------
# LaTeX labels and references
# ---------------------------------------------------------------------------


def test_latex_fixture_reports_exactly_the_deliberate_problems() -> None:
    folder = FIXTURES / "latex_manuscript"
    document = extract_document_with_quality(
        "manuscript.tex", (folder / "manuscript.tex").read_bytes()
    )
    bib_text = (folder / "references.bib").read_text(encoding="utf-8")
    report = analyse_citations(document.check_text, bib_text)

    findings = build_findings(
        document.raw_text,
        report,
        [],
        check_text=document.check_text,
        source_kind="tex",
        bib_text=bib_text,
        quality=document.quality,
    )

    assert document.quality.level == "good"
    assert _titles(findings) == [
        "A reference points to a label that does not exist",
        "A label is defined twice",
        "The same work is in the .bib file under more than one key",
        "A figure or table is never referred to in the text",
        "A DOI is malformed",
        "A doi field includes a link prefix",
        "Both British and American spellings are used",
    ]
    assert "fig:missing" in findings[0].detail
    assert findings[0].quotes[0].location == "line 60, in \u201cResults\u201d"
    assert "nguyen2018, nguyen2018dup" in findings[2].detail
    assert "oedegaard2022" in findings[4].quotes[0].location
    assert "today" not in document.raw_text.lower()
    assert "0.3 metre per second" in document.raw_text


def test_latex_references_resolve_in_many_forms() -> None:
    source = r"""\begin{document}
\section{A}\label{sec:a}
\begin{figure}\caption{X}\label{fig:a}\end{figure}
\begin{equation}x=1\label{eq:a}\end{equation}
See \cref{fig:a,sec:a}, \eqref{eq:a}, \Cref{sec:a} and \hyperref[fig:a]{the figure}.
% \ref{fig:commented} is in a comment
\iffalse \ref{fig:hidden} \fi
\end{document}"""

    assert latex_findings(source) == []


def test_latex_missing_inputs_lower_confidence() -> None:
    source = "\\begin{document}\\input{figures}\nSee Figure~\\ref{fig:map}.\\end{document}"

    finding = latex_findings(source, incomplete=True)[0]

    assert finding.severity == "medium"
    assert finding.confidence == "medium"
    assert "not uploaded" in finding.detail


def test_latex_labels_built_by_macros_lower_confidence() -> None:
    source = (
        "\\newcommand{\\fig}[1]{\\label{fig:#1}}\n\\begin{document}\n"
        "\\fig{map} See \\ref{fig:map}.\n\\end{document}"
    )

    assert latex_findings(source)[0].severity == "medium"


# ---------------------------------------------------------------------------
# DOIs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "doi",
    [
        "10.1000/xyz123",
        "10.1016/S0140-6736(97)11096-0",
        "10.1002/(SICI)1097-0258(19980430)17:8<857::AID-SIM777>3.0.CO;2-E",
        "10.48550/arXiv.2101.00001",
        "10.5555/synth.2020.003",
    ],
)
def test_valid_dois(doi: str) -> None:
    assert doi_problem(doi) is None


@pytest.mark.parametrize(
    ("doi", "problem"),
    [
        ("10.1000 xyz123", "space"),
        ("10.1000\u2013xyz", "dash"),
        ("1000/xyz", "10."),
        ("10.1000xyz", "/"),
        ("10.10/xyz", "four or more digits"),
        ("https://doi.org/10.1000/xyz", "prefix appears twice"),
        ("10.1000/", "missing"),
    ],
)
def test_malformed_dois(doi: str, problem: str) -> None:
    assert problem in doi_problem(doi)


def test_doi_split_across_lines_in_a_pdf_is_joined() -> None:
    text = (
        "Body.\n\nReferences\n"
        "[1] A. Author, A study, J. Synth. 1 (2020) 1-9. doi:10.5555/\nsynth.0001\n"
        "[2] B. Author, Another, J. Synth. 2 (2021) 2-9. https://doi.org/10.5555/synth.0002.\n"
    )

    assert reference_integrity_findings(text, text, "pdf") == []


def test_malformed_doi_in_a_reference_list() -> None:
    text = (
        "Body.\n\nReferences\n"
        "[1] A. Author, A study, J. Synth. 1 (2020) 1-9. https://doi.org/https://doi.org/10.5555/x\n"
        "[2] B. Author, A DOI primer, J. Synth. 2 (2021) 2-9. doi: 10.5555 synth.2\n"
    )

    findings = reference_integrity_findings(text, text, "docx")

    assert _titles(findings) == ["2 DOIs are malformed"]
    assert [quote.location.split(":")[0] for quote in findings[0].quotes] == ["[1]", "[2]"]


def test_the_word_doi_in_a_title_is_not_a_doi() -> None:
    text = "Body.\n\nReferences\n[1] A. Author, How DOI names work, J. Synth. 1 (2020) 1-9.\n"

    assert reference_integrity_findings(text, text, "docx") == []


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------


def test_duplicate_references_by_doi_and_by_text() -> None:
    entries = [
        ("[1]", "A. Author, Mixing in estuaries, J. Synth. 1 (2020) 1-9. doi:10.5555/a1"),
        ("[2]", "B. Author, Tides, J. Synth. 2 (2019) 3-9. doi:10.5555/B2"),
        ("[3]", "C. Author, Other tides, J. Synth. 3 (2018) 4-9. https://doi.org/10.5555/b2"),
        ("[4]", "D. Author, Salt fluxes in a synthetic channel, Synth. Lett. 4 (2017) 5-9."),
        ("[5]", "D. Author, Salt fluxes in a synthetic channel, Synth. Lett. 4 (2017) 5–9."),
    ]

    findings = duplicate_findings_from_entries(entries)

    assert _titles(findings) == ["The same work is listed more than once"]
    assert "[2] and [3]" in findings[0].detail and "[4] and [5]" in findings[0].detail


def test_similar_but_different_references_are_not_duplicates() -> None:
    entries = [
        ("[1]", "Smith, J. (2020a). Mixing in a synthetic estuary, part 1. J. Synth. 1, 1-9."),
        ("[2]", "Smith, J. (2020b). Mixing in a synthetic estuary, part 2. J. Synth. 1, 10-19."),
        ("[3]", "Smith, J. (2021). Mixing in a synthetic estuary, part 1. J. Synth. 2, 1-9."),
    ]

    assert duplicate_findings_from_entries(entries) == []


def test_near_duplicates_are_reported_with_medium_confidence() -> None:
    entries = [
        (
            "[1]",
            "Smith, J., Jones, K. and Lee, M. (2019). Seasonal mixing in a synthetic "
            "estuary. Journal of Synthetic Research 12, 101-120.",
        ),
        (
            "[2]",
            "Smith J, Jones K, Lee M (2019) Seasonal mixing in a synthetic estuary. "
            "Journal of Synthetic Research 12: 101-120. Preprint.",
        ),
    ]

    findings = duplicate_findings_from_entries(entries)

    assert _titles(findings) == ["Some entries look like the same work"]
    assert findings[0].confidence == "medium"


# ---------------------------------------------------------------------------
# Formatting consistency
# ---------------------------------------------------------------------------


def _entries(names: list[str]) -> list[tuple[str, str]]:
    return [
        (f"[{number}]", f"{name} (20{10 + number}). Study {number}. J. Synth. {number}, 1-9.")
        for number, name in enumerate(names, start=1)
    ]


def test_one_entry_with_a_different_name_order_is_reported() -> None:
    names = [f"Smith{letter}, J." for letter in "ABCDEFGHI"]
    names[4] = "J. Brown"

    findings = formatting_findings(_entries(names))

    assert _titles(findings) == ["Author names are written in more than one order"]
    assert findings[0].severity == "low"
    assert findings[0].quotes[0].location == "[5]"


def test_mixed_name_orders_without_a_clear_majority_are_not_reported() -> None:
    names = ["Smith, J.", "K. Jones", "Lee, M.", "N. Brown", "Ali, R.", "S. Khan", "Wu, T."]

    assert formatting_findings(_entries(names)) == []


def test_short_reference_lists_are_not_judged_on_formatting() -> None:
    names = ["Smith, J.", "Jones, K.", "Lee, M.", "N. Brown"]

    assert formatting_findings(_entries(names)) == []


# ---------------------------------------------------------------------------
# Spelling consistency
# ---------------------------------------------------------------------------


def test_mixed_spellings_are_reported_at_low_severity() -> None:
    body = (
        "We optimise the parameters and then optimize the grid. The colour scale and the "
        "color bar differ. We analyse the data, then analyzed it again. The data set and "
        "the dataset are the same."
    )

    findings = spelling_findings(body)

    assert _titles(findings) == [
        "Both -ise and -ize spellings are used",
        "Both \u201canalyse\u201d and \u201canalyze\u201d spellings are used",
        "Both British and American spellings are used",
        "The same term is written in different ways",
    ]
    assert {finding.severity for finding in findings} == {"low"}


def test_consistent_spelling_names_and_references_are_left_alone() -> None:
    body = (
        "We optimize and normalize the data, following the World Health Organisation and "
        "the Center for Synthetic Studies. The analyses were repeated; we analyze twice. "
        "The size of the organism and the exercise were recorded."
    )
    text = body + "\n\nReferences\n[1] A. Author, Optimising colour models, 2020.\n"

    assert spelling_findings(body) == []
    assert not [
        finding
        for finding in integrity_findings(text, source_kind="docx")
        if finding.category == "Consistency"
    ]


def test_different_works_sharing_a_doi_are_reported_less_severely() -> None:
    entries = [
        (
            "[1]",
            "A. Author, Tides in estuaries, in: Synthetic Seas, 2020, pp. 1-20. doi:10.5555/bk",
        ),
        (
            "[2]",
            "B. Writer, Storm surges and waves, in: Synthetic Seas, 2020, 21-40. doi:10.5555/bk",
        ),
    ]

    findings = duplicate_findings_from_entries(entries)

    assert _titles(findings) == ["Different entries give the same DOI"]
    assert findings[0].severity == "medium"


def test_latex_labels_given_as_options_are_defined() -> None:
    source = (
        "\\begin{document}\n\\begin{lstlisting}[language=Python, label=lst:fit]\nx = 1\n"
        "\\end{lstlisting}\nListing~\\ref{lst:fit} fits the model.\n\\end{document}"
    )

    assert latex_findings(source) == []
