"""Retraction checks, with a stand-in for the Crossref API.

The record shapes follow what Crossref returned in December 2026 for three
well-known retracted papers: an ``updated-by`` list on the retracted work
(entries with ``type``, ``source``, ``DOI`` and ``updated``), an
``update-to`` list on the retraction notice, and a "RETRACTED:" prefix on some
publishers' titles. The records below are invented and use the 10.5555 test
prefix; no test touches the network.
"""

from __future__ import annotations

from feedback.reference_checker import (
    CONFIRMED,
    MISMATCH,
    Reference,
    reference_findings,
    retraction_status,
    verify_reference,
)

TEXT = "A. Author and B. Author, Tidal mixing in a synthetic estuary, J. Synth. Res. 12"
RETRACTION = {
    "type": "retraction",
    "label": "Retraction",
    "source": "retraction-watch",
    "DOI": "10.5555/notice.1",
    "updated": {"date-parts": [[2021, 3, 4]]},
}
CORRECTION = {
    "type": "correction",
    "source": "publisher",
    "DOI": "10.5555/erratum.1",
    "updated": {"date-parts": [[2019, 1, 2]]},
}
CONCERN = {
    "type": "expression_of_concern",
    "source": "publisher",
    "DOI": "10.5555/concern.1",
    "updated": {"date-parts": [[2020, 6, 1]]},
}


def _work(updated_by: list | None = None, title: str = "Tidal mixing in a synthetic estuary"):
    record = {
        "DOI": "10.5555/work.1",
        "title": [title],
        "author": [{"family": "Author"}],
        "issued": {"date-parts": [[2018, 5]]},
    }
    if updated_by is not None:
        record["updated-by"] = updated_by
    return record


NOTICE = {
    "DOI": "10.5555/notice.1",
    "title": ["Retraction notice to “Tidal mixing in a synthetic estuary”"],
    "author": [],
    "issued": {"date-parts": [[2021, 3]]},
    "update-to": [{"type": "retraction", "source": "publisher", "DOI": "10.5555/work.1"}],
}


def make_fetch(works: dict | None = None, search: list | None = None):
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        if "?" in url:
            return 200, {"message": {"items": search or []}}
        doi = url.removeprefix("https://api.crossref.org/works/")
        item = (works or {}).get(doi)
        return (200, {"message": item}) if item else (404, None)

    fetch.calls = calls
    return fetch


def test_retraction_status_reads_updated_by() -> None:
    kind, detail = retraction_status(_work([CORRECTION, RETRACTION]))

    assert kind == "retraction"
    assert "4 March 2021" in detail
    assert "10.5555/notice.1" in detail
    assert "Retraction Watch" in detail


def test_corrections_alone_are_not_reported() -> None:
    assert retraction_status(_work([CORRECTION])) == ("", "")
    assert retraction_status(_work()) == ("", "")


def test_retracted_title_prefix_is_enough() -> None:
    kind, detail = retraction_status(_work(title="RETRACTED: Tidal mixing in an estuary"))

    assert kind == "retraction"
    assert "RETRACTED" in detail


def test_retraction_outranks_an_expression_of_concern() -> None:
    assert retraction_status(_work([CONCERN, RETRACTION]))[0] == "retraction"
    assert retraction_status(_work([CONCERN]))[0] == "expression_of_concern"


def test_doi_lookup_reports_a_retracted_work() -> None:
    reference = Reference("[3]", f"{TEXT} (2018).", doi="10.5555/work.1")
    fetch = make_fetch(works={"10.5555/work.1": _work([RETRACTION])})

    result = verify_reference(reference, fetch)
    notes, findings = reference_findings([result])

    assert result.status == CONFIRMED
    assert result.retraction == "retraction"
    retracted = [finding for finding in findings if "retracted" in finding.title]
    assert len(retracted) == 1
    assert retracted[0].severity == "high"
    assert retracted[0].quotes[0].location.startswith("[3]: Crossref records")
    assert any("Retraction Watch" in note for note in notes)


def test_retracted_prefix_does_not_stop_the_title_matching() -> None:
    reference = Reference("[4]", f"{TEXT} (2018).")
    fetch = make_fetch(search=[_work(title="RETRACTED: Tidal mixing in a synthetic estuary")])

    result = verify_reference(reference, fetch)

    assert result.status == CONFIRMED
    assert result.retraction == "retraction"
    assert "updated-by" in fetch.calls[0]


def test_search_uses_the_notice_but_never_matches_it() -> None:
    reference = Reference("[5]", f"{TEXT} (2018).")
    fetch = make_fetch(search=[NOTICE, _work()])

    result = verify_reference(reference, fetch)

    assert result.status == CONFIRMED
    assert result.matched_doi == "10.5555/work.1"
    assert result.retraction == "retraction"


def test_a_notice_alone_is_not_a_match() -> None:
    reference = Reference("[6]", f"{TEXT} (2018).")

    result = verify_reference(reference, make_fetch(search=[NOTICE]))

    assert result.status != CONFIRMED
    assert not result.retraction


def test_doi_of_a_different_work_does_not_carry_its_retraction() -> None:
    other = _work([RETRACTION], title="Wind stress over a synthetic shelf sea")
    reference = Reference("[7]", f"{TEXT} (2018).", doi="10.5555/work.1")

    result = verify_reference(reference, make_fetch(works={"10.5555/work.1": other}))

    assert result.status == MISMATCH
    assert not result.retraction


def test_expression_of_concern_is_medium() -> None:
    reference = Reference("[8]", f"{TEXT} (2018).", doi="10.5555/work.1")
    result = verify_reference(reference, make_fetch(works={"10.5555/work.1": _work([CONCERN])}))

    _notes, findings = reference_findings([result])

    concern = [finding for finding in findings if "concern" in finding.title]
    assert [finding.severity for finding in concern] == ["medium"]
    assert not [finding for finding in findings if "retracted" in finding.title]


def test_a_search_match_with_another_year_does_not_carry_a_retraction() -> None:
    reference = Reference("[9]", f"{TEXT} (2011).")
    fetch = make_fetch(search=[_work([RETRACTION])])

    result = verify_reference(reference, fetch)

    assert result.status == MISMATCH
    assert not result.retraction
