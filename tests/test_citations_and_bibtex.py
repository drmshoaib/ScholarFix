"""Tests for citation extraction, reference-list checks and BibTeX matching."""

from __future__ import annotations

from collections import Counter

from bibtex.bib_matcher import (
    extract_bib_resources,
    extract_cite_keys,
    find_entry,
    match_bibliography,
    match_keys,
    parse_bibtex,
)
from feedback.citation_checker import (
    analyse_citations,
    extract_author_year_citations,
    extract_numeric_citations,
    split_reference_list,
)

BIB = r"""
% a comment line
@string{jfm = "Journal of Fluid Mechanics"}
@article{smith2024,
  author  = {Smith, Jane and {van der Berg}, Piet},
  title   = {A {Nested} title, with commas},
  journal = jfm,
  year    = 2024,
}
@book{doe2021, title = "Only a title"}
@misc{extra, title = {Unused}, author = {M{\"u}ller, Hans}, year = {2019}}
@article{smith2024, title = {Duplicate}}
"""


def test_numeric_citations_expand_lists_and_ranges() -> None:
    counts = extract_numeric_citations("See [1], [2, 4] and [6-8]; also [1].")

    assert counts == Counter({1: 2, 2: 1, 4: 1, 6: 1, 7: 1, 8: 1})


def test_numeric_citations_ignore_intervals_and_latex_arguments() -> None:
    assert not extract_numeric_citations(r"x in [0, 1], \\[2] and \includegraphics[3]{f}")


def test_author_year_citations_cover_common_forms() -> None:
    counts = extract_author_year_citations(
        "Shown before (Smith and Jones, 2020; see Doe et al., 2021, p. 4). "
        "However, Lee & Park (2019) and van Dijk et al. (2018b) disagree. "
        "In March (2020) nothing happened (n = 2020)."
    )

    assert counts == Counter(
        {("Smith", "2020"): 1, ("Doe", "2021"): 1, ("Lee", "2019"): 1, ("van Dijk", "2018b"): 1}
    )


def test_split_reference_list_uses_last_heading() -> None:
    body, references = split_reference_list("Text [1].\n\nReferences\n[1] Smith.\n")

    assert "[1] Smith" in references
    assert "[1] Smith" not in body
    assert split_reference_list("No list here.")[1] is None


def test_numeric_citations_are_reconciled_with_reference_list() -> None:
    report = analyse_citations(
        "We follow [1, 2] and [5].\n\nReferences\n[1] A.\n[2] B.\n[3] C.\n[5] E.\n"
    )

    assert report.issues == [
        "In the reference list but never cited: [3].",
        "Reference list numbering skips: [4].",
    ]
    assert any("3 distinct" in line for line in report.summary)


def test_numeric_citations_missing_from_reference_list() -> None:
    report = analyse_citations("As in [1] and [7].\n\n4. References\n1. A.\n2. B.\n")

    assert "Cited but not in the reference list: [7]." in report.issues


def test_author_year_citations_are_checked_against_reference_text() -> None:
    report = analyse_citations(
        "As shown (Smith, 2020) and by Doe (2021).\n\n"
        "References\nSmith, J. (2020). A title. Journal.\n"
    )

    assert report.issues == ["No reference-list entry found for: Doe (2021)."]


def test_no_citations_reported() -> None:
    assert analyse_citations("Plain prose.").messages() == ["No citations found."]


def test_parse_bibtex_reads_entries_and_fields() -> None:
    entries = parse_bibtex(BIB)

    assert [entry.key for entry in entries] == ["smith2024", "doe2021", "extra", "smith2024"]
    first = entries[0]
    assert first.entry_type == "article"
    assert first.fields["title"] == "A {Nested} title, with commas"
    assert first.fields["journal"] == "jfm"
    assert first.year == "2024"
    assert first.surnames == ["smith", "van der berg"]
    assert entries[2].surnames == ["müller"] or entries[2].surnames == ["muller"]


def test_extract_cite_keys_handles_variants_and_comments() -> None:
    keys = extract_cite_keys(
        r"See \citep[p.~3]{a, b} and \textcite{c}; \autocite*[see][4]{a}. % \cite{ghost}"
        "\n" r"\setcitestyle{numbers} \nocite{*}"
    )

    assert keys == Counter({"a": 2, "b": 1, "c": 1, "*": 1})


def test_match_keys_suggests_close_keys() -> None:
    missing, unused, suggestions = match_keys(["Smith2024", "lee19"], ["smith2024", "extra"])

    assert missing == ["Smith2024", "lee19"]
    assert unused == ["smith2024", "extra"]
    assert suggestions == {"Smith2024": "smith2024"}


def test_match_bibliography_reports_problems() -> None:
    report = match_bibliography(Counter({"smith2024": 2, "doe2021": 1, "lee19": 1}), BIB)

    assert report.missing == ["lee19"]
    assert report.unused == ["extra"]
    assert report.duplicates == ["smith2024"]
    assert report.incomplete == {"doe2021": ["author", "year"]}
    assert any("lee19" in line for line in report.issues())


def test_latex_source_is_matched_against_bib_file() -> None:
    source = r"\documentclass{article} We use \cite{smith2024,lee19}. \bibliography{refs}"

    without_bib = analyse_citations(source)
    assert not without_bib.issues
    assert any("refs.bib" in line for line in without_bib.summary)
    assert extract_bib_resources(source) == ["refs.bib"]

    with_bib = analyse_citations(source, BIB)
    assert "Cited but not in the BibTeX file: lee19." in with_bib.issues


def test_latex_source_is_matched_against_bibitems() -> None:
    report = analyse_citations(
        r"See \cite{a} and \cite{b}. \begin{thebibliography}{9} \bibitem{a} A. "
        r"\bibitem[C]{c} C. \end{thebibliography}"
    )

    assert report.issues == [
        "Cited but no \\bibitem defines it: b.",
        "\\bibitem entries never cited: c.",
    ]


def test_author_year_citations_are_matched_against_bib_file() -> None:
    report = analyse_citations("As shown (Smith, 2024) and (Doe, 2021).", BIB)

    assert report.issues == ["No BibTeX entry matches: Doe (2021)."]
    assert find_entry(parse_bibtex(BIB), "Smith", "2024").key == "smith2024"
