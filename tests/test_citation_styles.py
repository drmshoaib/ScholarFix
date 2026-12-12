"""Citation styles, non-ASCII names and false-positive measurements on synthetic fixtures.

The fixtures in tests/fixtures/ are invented manuscripts. Each contains a known
number of deliberate citation problems and a set of distractors that look like
citations but are not (intervals, units, "Census (2020)", "COVID-19 (2020)").
The tests assert that exactly the deliberate problems are reported.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from bibtex.bib_matcher import find_entry, parse_bibtex
from feedback.citation_checker import (
    analyse_citations,
    extract_author_year_citations,
    extract_numeric_citations,
    extract_superscript_citations,
    fold,
    split_reference_list,
)
from feedback.findings import citation_findings

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Numeric and superscript
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("See [1].", {1: 1}),
        ("See [1,3].", {1: 1, 3: 1}),
        ("See [1–5].", {n: 1 for n in range(1, 6)}),
        ("See [1-5].", {n: 1 for n in range(1, 6)}),
        ("See [2, 4–6; 9].", {2: 1, 4: 1, 5: 1, 6: 1, 9: 1}),
    ],
)
def test_numeric_forms(text: str, expected: dict[int, int]) -> None:
    assert extract_numeric_citations(text) == Counter(expected)


@pytest.mark.parametrize(
    "text",
    [
        "The depth z lies in the interval [0, 1].",
        "The period T ∈ [1, 2] days.",
        "The vector θ = [2, 3] is fixed.",
        "Values in the range [3, 5] were tried.",
        "A large gap [1-200] is not a range of references.",
    ],
)
def test_intervals_are_not_citations(text: str) -> None:
    assert not extract_numeric_citations(text)


def test_superscript_citations_and_units_are_told_apart() -> None:
    text = (
        "Lagoons mix within hours²,³ and wind dominates⁴⁻⁶. The area is 12 km², the current "
        "0.3 m s⁻¹, the decay 10⁻³ per second, R² = 0.91, σ² is small and Ca²⁺ was measured."
    )

    assert extract_superscript_citations(text) == Counter({2: 1, 3: 1, 4: 1, 5: 1, 6: 1})


def test_numeric_fixture_reports_only_the_deliberate_problems() -> None:
    report = analyse_citations(_fixture("numeric_manuscript.txt"))

    assert sorted(report.numeric) == [*range(1, 18), 21]
    assert report.issues == [
        "Cited but not in the reference list: [21].",
        "In the reference list but never cited: [19].",
        "Reference list numbering skips: [18].",
    ]


def test_appendix_after_references_is_not_part_of_the_list() -> None:
    body, references = split_reference_list(_fixture("numeric_manuscript.txt"))

    assert "Appendix A" in body and "Average over a tidal cycle" in body
    assert "Appendix" not in references


def test_superscript_fixture_is_reconciled_with_lower_confidence() -> None:
    report = analyse_citations(_fixture("superscript_manuscript.txt"))

    assert report.numeric_from_superscripts
    assert sorted(report.numeric) == list(range(1, 13))
    assert report.issues == ["Cited but not in the reference list: [12]."]
    assert report.issue_confidence == ["medium"]
    finding = citation_findings(report)[0]
    assert finding.severity == "medium"
    assert "superscript" in finding.detail


def test_superscripts_are_ignored_without_a_numbered_reference_list() -> None:
    text = "Mixing is fast¹ and slow². Wind matters³.\n\nReferences\nSmith, J. (2020). A title.\n"

    report = analyse_citations(text)

    assert not report.numeric and not report.issues


# ---------------------------------------------------------------------------
# Author-year
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(Smith 2020)", [("Smith", "2020")]),
        ("(Smith and Jones 2020)", [("Smith", "2020")]),
        ("(Smith et al. 2020a)", [("Smith", "2020a")]),
        ("(Smith 2020; Jones 2019)", [("Jones", "2019"), ("Smith", "2020")]),
        ("(Smith 2020, 2021)", [("Smith", "2020"), ("Smith", "2021")]),
        ("(Nguyen et al., 2018a, b)", [("Nguyen", "2018a"), ("Nguyen", "2018b")]),
        ("Smith (2020) showed", [("Smith", "2020")]),
        ("Smith's (2015) review", [("Smith", "2015")]),
        ("(Müller 2019)", [("Müller", "2019")]),
        ("(Ó Briain and García 2020)", [("Ó Briain", "2020")]),
        ("(De Silva 2017; Le 2021)", [("De Silva", "2017"), ("Le", "2021")]),
        ("(see van Dijk et al. 2016)", [("van Dijk", "2016")]),
        ("(Łukasiewicz, in press)", [("Łukasiewicz", "in press")]),
        ("(Brown, n.d.)", [("Brown", "n.d.")]),
        ("[Smith and Jones 2020]", [("Smith", "2020")]),
    ],
)
def test_author_year_forms(text: str, expected: list[tuple[str, str]]) -> None:
    assert sorted(extract_author_year_citations(text)) == expected


@pytest.mark.parametrize(
    "text",
    [
        "In March (2020) the instruments were serviced.",
        "Profiles from the Summer (2019) campaign.",
        "The COVID-19 (2020) restrictions.",
        "After the Census (2021) was published.",
        "Table 2 (2021) lists the stations.",
        "Python (2020 release) was used.",
    ],
)
def test_capitalised_words_before_years_are_not_citations(text: str) -> None:
    assert not extract_author_year_citations(text)


def test_author_year_fixture_has_no_false_positives() -> None:
    """20 distinct citations with non-ASCII names and six distractors; one is missing."""
    report = analyse_citations(_fixture("author_year_manuscript.txt"))

    assert len(report.author_year) == 20
    assert report.issues == ["No reference-list entry found for: Walker (2012)."]
    assert report.issue_confidence == ["high"]


def test_accents_and_particles_match_the_reference_list() -> None:
    text = (
        "As shown (Muller 2019; Garcia 2020; Dijk 2016).\n\nReferences\n"
        "Müller, H. (2019). Storms.\nGarcía, L. (2020). Priors.\n"
        "van Dijk, A. (2016). Long mixing.\n"
    )

    assert analyse_citations(text).issues == []
    assert fold("Ødegaard Łukasiewicz Müller") == "odegaard lukasiewicz muller"


def test_uncertain_narrative_citations_are_reported_less_severely() -> None:
    text = "Argo (2020) floats were used.\n\nReferences\nSmith, J. (2020). A title. Journal.\n"

    report = analyse_citations(text)

    assert report.issue_confidence == ["medium"]
    assert "may not be citations" in report.issues[0]
    assert citation_findings(report)[0].severity == "medium"


def test_bib_matching_decodes_latex_accents() -> None:
    entries = parse_bibtex(
        r"""@article{a, author={M{\"u}ller, Hans and {\'O} Briain, D.}, year=2019, title={T}}
        @article{b, author={{\O}degaard, K. and Garc{\'\i}a, L.}, year=2020, title={T}}
        @article{c, author={Dijk, A. van}, year=2018, title={T}}"""
    )

    assert find_entry(entries, "Müller", "2019").key == "a"
    assert find_entry(entries, "Ó Briain", "2019").key == "a"
    assert find_entry(entries, "Ødegaard", "2020").key == "b"
    assert find_entry(entries, "van Dijk", "2018").key == "c"
    bib = r"""@article{a, author={M{\"u}ller, Hans}, year=2019, title={T}}
        @article{b, author={{\O}degaard, K.}, year=2020, title={T}}"""
    assert analyse_citations("As shown (Müller 2019; Ødegaard 2020).", bib).issues == []


def test_mixed_styles_need_several_of_each() -> None:
    two_each = "As in [1] and [2], and (Smith 2020; Jones 2021).\n"
    three_each = "As in [1], [2] and [3], and (Smith 2020; Jones 2021; Lee 2019).\n"

    assert "style" not in analyse_citations(two_each).issue_kinds
    report = analyse_citations(three_each)
    assert report.issue_kinds[-1] == "style"
    assert report.issue_confidence[-1] == "medium"
