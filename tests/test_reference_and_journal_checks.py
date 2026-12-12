"""Tests for reference verification and journal-requirement checks.

The reference checker is exercised with a stand-in for the HTTP layer, so no
test touches the network.
"""

from __future__ import annotations

import json
from pathlib import Path

from feedback.citation_checker import analyse_citations
from feedback.findings import build_findings
from feedback.journal_checker import (
    JournalRequirements,
    journal_findings,
    load_profiles,
    manuscript_facts,
    sections_present,
)
from feedback.reference_checker import (
    CONFIRMED,
    DOI_MISSING,
    ERROR,
    MISMATCH,
    NOT_FOUND,
    SKIPPED,
    Reference,
    ReferenceCheckError,
    collect_references,
    reference_findings,
    references_from_text,
    verify_reference,
    verify_references,
)

HAARIO = {
    "DOI": "10.2307/3318737",
    "title": ["An Adaptive <i>Metropolis</i> Algorithm"],
    "author": [{"family": "Haario"}, {"family": "Saksman"}],
    "issued": {"date-parts": [[2001, 4]]},
}
HAARIO_TEXT = "H. Haario, E. Saksman and J. Tamminen, An adaptive Metropolis algorithm, Bernoulli 7"


def make_fetch(works: dict | None = None, search: list | None = None, handles: set | None = None):
    """Build a fetch function serving canned Crossref and DOI-handle responses."""
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        if url.startswith("https://doi.org/api/handles/"):
            doi = url.removeprefix("https://doi.org/api/handles/")
            return (200, {"responseCode": 1}) if doi in (handles or set()) else (404, None)
        if "?" in url:
            return 200, {"message": {"items": search or []}}
        doi = url.removeprefix("https://api.crossref.org/works/")
        item = (works or {}).get(doi)
        return (200, {"message": item}) if item else (404, None)

    fetch.calls = calls
    return fetch


def test_reference_with_valid_doi_is_confirmed() -> None:
    reference = Reference("[1]", f"{HAARIO_TEXT} (2001).", doi="10.2307/3318737")

    result = verify_reference(reference, make_fetch(works={"10.2307/3318737": HAARIO}))

    assert result.status == CONFIRMED
    assert "An Adaptive Metropolis Algorithm" in result.detail


def test_doi_pointing_to_another_work_is_a_mismatch() -> None:
    reference = Reference(
        "[2]", "Smith, Quantum gravity in estuaries, 2015.", doi="10.2307/3318737"
    )

    result = verify_reference(reference, make_fetch(works={"10.2307/3318737": HAARIO}))

    assert result.status == MISMATCH
    assert "different work" in result.detail


def test_unregistered_doi_is_reported_missing() -> None:
    reference = Reference("[3]", "Someone, Something, 2020.", doi="10.1234/nope")

    assert verify_reference(reference, make_fetch()).status == DOI_MISSING


def test_doi_registered_outside_crossref_is_skipped() -> None:
    reference = Reference("[4]", "Vaswani, Attention is all you need.", doi="10.48550/arXiv.1")
    fetch = make_fetch(handles={"10.48550/arXiv.1"})

    assert verify_reference(reference, fetch).status == SKIPPED


def test_search_confirms_and_flags_year_and_author() -> None:
    fetch = make_fetch(search=[HAARIO])

    confirmed = verify_reference(Reference("[5]", f"{HAARIO_TEXT} (2001)."), fetch)
    wrong_year = verify_reference(Reference("[6]", f"{HAARIO_TEXT} (2011)."), fetch)
    wrong_author = verify_reference(
        Reference("[7]", "J. Smith, An adaptive Metropolis algorithm, Bernoulli 7 (2001)."), fetch
    )

    assert confirmed.status == CONFIRMED and confirmed.matched_doi == "10.2307/3318737"
    assert wrong_year.status == MISMATCH and "2001" in wrong_year.detail
    assert wrong_author.status == MISMATCH and "Haario" in wrong_author.detail


def test_search_prefers_record_with_matching_year() -> None:
    reprint = {**HAARIO, "DOI": "10.9999/reprint", "issued": {"date-parts": [[2021]]}}

    result = verify_reference(
        Reference("[8]", f"{HAARIO_TEXT} (2001)."), make_fetch(search=[reprint, HAARIO])
    )

    assert result.status == CONFIRMED and result.matched_doi == "10.2307/3318737"


def test_search_without_match_is_not_found() -> None:
    other = {"DOI": "10.1/x", "title": ["Tidal straining in estuaries"], "author": []}

    result = verify_reference(
        Reference("[9]", f"{HAARIO_TEXT} (2001)."), make_fetch(search=[other])
    )

    assert result.status == NOT_FOUND


def test_books_theses_and_preprints_are_not_looked_up() -> None:
    fetch = make_fetch()

    book = verify_reference(Reference("knuth", "Knuth, The TeXbook, 1984.", kind="book"), fetch)
    thesis = verify_reference(Reference("[10]", "A. Author, PhD thesis, Leeds, 2019."), fetch)

    assert book.status == SKIPPED and thesis.status == SKIPPED
    assert fetch.calls == []


def test_verify_references_keeps_order_and_survives_network_errors() -> None:
    def fetch(url: str):
        if "Broken" in url:
            raise ReferenceCheckError("connection reset")
        return 200, {"message": {"items": [HAARIO]}}

    references = [
        Reference("[1]", f"{HAARIO_TEXT} (2001)."),
        Reference("[2]", "Broken, A title that fails, Journal, 2020."),
    ]
    progress: list[tuple[int, int]] = []

    results = verify_references(
        references, fetch, on_progress=lambda done, total: progress.append((done, total))
    )

    assert [result.status for result in results] == [CONFIRMED, ERROR]
    assert sorted(progress) == [(1, 2), (2, 2)]


def test_reference_findings_group_by_outcome() -> None:
    fetch = make_fetch(search=[])
    results = [
        verify_reference(Reference("[1]", "Someone, Something, 2020.", doi="10.1234/nope"), fetch),
        verify_reference(Reference("[2]", "Nobody, An untraceable article, Journal, 2020."), fetch),
        verify_reference(Reference("[3]", "A. Author, PhD thesis, Leeds, 2019."), fetch),
    ]

    summary, findings = reference_findings(results)

    assert summary[0].startswith("References checked online: 0 of 2 confirmed")
    assert [finding.severity for finding in findings] == ["high", "medium"]
    assert findings[0].quotes[0].location.startswith("[1]:")
    assert all(finding.category == "References" for finding in findings)


def test_collect_references_from_each_source() -> None:
    numbered = collect_references(
        "Text [1].\n\nReferences\n[1] A. Author, First title here, 2020.\n"
    )
    assert [reference.label for reference in numbered] == ["[1]"]

    bibitems = collect_references(
        r"\cite{a} \begin{thebibliography}{9} \bibitem{a} A. Author, \emph{Some title}, "
        r"doi:10.1000/xyz. \end{thebibliography}"
    )
    assert bibitems[0].label == "a" and bibitems[0].doi == "10.1000/xyz"
    assert "\\emph" not in bibitems[0].text

    bib = "@article{a, author={Smith, J.}, title={T}, year=2020}\n@book{b, title={Unused}}"
    from_bib = collect_references(r"We cite \cite{a}.", bib)
    assert [(reference.label, reference.kind) for reference in from_bib] == [("a", "article")]


def test_references_from_unnumbered_text() -> None:
    text = (
        "Smith, J. (2020). A first title about estuaries.\nJournal of Things, 1, 1-10.\n"
        "Jones, K. and Lee, P. (2019). A second title about mixing. Other Journal, 2, 5-9.\n"
    )

    assert len(references_from_text(text)) == 2


PAPER = (
    "Abstract\n" + "word " * 30 + "\n\n"
    "1. Introduction\nAs shown before [1] and [2], mixing matters. " + "text " * 100 + "\n\n"
    "Competing interests: none.\n\n"
    "References\n[1] A. Author, One, 2020.\n[2] B. Author, Two, 2021.\n"
    "[3] C. Author, Three, 2022.\n"
)


def test_manuscript_facts_and_sections() -> None:
    facts = manuscript_facts(PAPER, analyse_citations(PAPER))

    assert facts.abstract_words == 30
    assert 100 <= facts.main_text_words <= 120
    assert facts.reference_count == 3
    assert {"Abstract", "Introduction", "References", "Conflict of interest statement"} <= (
        facts.sections_present
    )
    assert "Methods" not in facts.sections_present
    assert "Methods" in sections_present("2 Materials and Methods\nText.")


def test_journal_findings_flag_limits_sections_and_style() -> None:
    requirements = JournalRequirements(
        name="Letter",
        abstract_words=20,
        main_text_words=50,
        max_references=2,
        required_sections=("Abstract", "Methods"),
        citation_style="Author-year",
    )

    summary, findings = journal_findings(
        requirements, manuscript_facts(PAPER, analyse_citations(PAPER))
    )

    titles = [finding.title for finding in findings]
    assert titles[0] == "Abstract: 30 words, and the limit is 20"
    assert any(title.startswith("Main text:") for title in titles)
    assert "References: 3 entries, and the limit is 2" in titles
    assert "Required section not found: Methods" in titles
    assert "Citations are numeric, and the journal asks for author-year" in titles
    assert summary[0].startswith("Letter requirements (5 not met)")


def test_journal_findings_when_requirements_are_met() -> None:
    requirements = JournalRequirements(name="Article", abstract_words=250, max_references=40)

    summary, findings = journal_findings(
        requirements, manuscript_facts(PAPER, analyse_citations(PAPER))
    )

    assert findings == []
    assert summary == [
        "Article requirements (all met): abstract 30 of 250 words; 3 of 40 references."
    ]


def test_requirements_round_trip_and_profiles(tmp_path: Path) -> None:
    requirements = JournalRequirements.from_dict(
        {
            "abstract_words": "150",
            "required_sections": ["Abstract", "Nonsense"],
            "citation_style": "X",
        }
    )
    assert requirements.abstract_words == 150
    assert requirements.required_sections == ("Abstract",)
    assert requirements.citation_style == "Either"
    assert JournalRequirements.from_dict(requirements.to_dict()) == requirements

    path = tmp_path / "profiles.json"
    path.write_text(json.dumps({"Letter": {"abstract_words": 150}}))
    assert load_profiles(path)["Letter"].name == "Letter"
    assert load_profiles(tmp_path / "missing.json") == {}

    shipped = Path(__file__).resolve().parents[1] / "assets" / "journal_profiles.json"
    assert load_profiles(shipped)


def test_build_findings_merges_extra_and_skips_generic_abstract_check() -> None:
    long_abstract = "Abstract\n" + "word " * 320 + "\n\nIntroduction\nShort text here.\n"
    report = analyse_citations(long_abstract)
    _summary, extra = journal_findings(
        JournalRequirements(abstract_words=250), manuscript_facts(long_abstract, report)
    )

    findings = build_findings(long_abstract, report, extra=extra, check_abstract_length=False)

    categories = [finding.category for finding in findings]
    assert categories[0] == "Journal requirements"
    assert "Structure" not in categories
    assert any(f.category == "Structure" for f in build_findings(long_abstract, report))


def test_section_headings_in_common_variants() -> None:
    text = (
        "1 | INTRODUCTION\nText.\n\n2 Data and Methods\nText.\n\n"
        "5 Summary and conclusions\nText.\n\nCode and data availability\nOn request.\n\n"
        "Acknowledgements\nThis work was funded by the Synthetic Research Council.\n"
    )

    found = sections_present(text)

    assert {"Introduction", "Methods", "Conclusion", "Data availability statement"} <= found
    assert "Funding statement" in found
    assert "Conclusion" in sections_present("6. Conclusions and outlook\nText.")
    assert "Data availability statement" in sections_present("Open Research\nText.")
    assert "Conflict of interest statement" in sections_present(
        "Competing financial interests\nNone."
    )
    assert "Conclusion" not in sections_present("4 Discussion\nWe conclude that it works.")


def test_shipped_profiles_require_only_near_universal_sections() -> None:
    shipped = Path(__file__).resolve().parents[1] / "assets" / "journal_profiles.json"

    for profile in load_profiles(shipped).values():
        assert set(profile.required_sections) <= {"Abstract", "Introduction", "References"}


def test_slightly_over_a_word_limit_is_medium() -> None:
    paper = "Abstract\n" + "word " * 252 + "\n\nIntroduction\nShort text.\n"
    facts = manuscript_facts(paper, analyse_citations(paper))

    _summary, slightly = journal_findings(JournalRequirements(abstract_words=250), facts)
    _summary, clearly = journal_findings(JournalRequirements(abstract_words=200), facts)

    assert facts.abstract_words == 252
    assert slightly[0].severity == "medium" and "differ a little" in slightly[0].detail
    assert clearly[0].severity == "high"


def test_main_text_count_excludes_material_after_the_references() -> None:
    paper = (
        "Introduction\n" + "text " * 100 + "\n\nReferences\n[1] A. Author, One, 2020.\n"
        "[2] B. Author, Two, 2021.\n\nAppendix A. Derivation\n" + "more " * 400 + "\n"
    )

    facts = manuscript_facts(paper, analyse_citations(paper))

    assert 100 <= facts.main_text_words <= 105
    assert facts.reference_count == 2


def test_word_count_includes_numbers_like_a_word_processor() -> None:
    paper = "Abstract\nThe mean is 3.2 m, from 1990 to 2020 – see Fig. 2.\n\nIntroduction\nText.\n"

    facts = manuscript_facts(paper, analyse_citations(paper))

    assert facts.abstract_words == 12
