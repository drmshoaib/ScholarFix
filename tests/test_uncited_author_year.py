"""Uncited references in author-year manuscripts (ACC-6)."""

from __future__ import annotations

from feedback.citation_checker import analyse_citations
from feedback.findings import citation_findings


def _uncited(text: str) -> list[tuple[str, str]]:
    """Messages and confidences of the uncited issues."""
    report = analyse_citations(text)
    return [
        (message, confidence)
        for kind, message, confidence in zip(
            report.issue_kinds, report.issues, report.issue_confidence, strict=True
        )
        if kind == "uncited"
    ]


BODY = (
    "Earlier work (Smith & Jones, 2020) set the scene. Lee and Park (2019) extended it, "
    "and several groups agree (Brown et al., 2018; Wu, 2021).\n\n"
)


def test_uncited_entry_is_reported() -> None:
    text = (
        BODY
        + "References\n\n"
        + "Smith, J., & Jones, K. (2020). First title. Journal A, 1, 1-10.\n\n"
        + "Lee, A., & Park, B. (2019). Second title. Journal B, 2, 1-10.\n\n"
        + "Brown, C., Green, D., & White, E. (2018). Third title. Journal C, 3, 1-10.\n\n"
        + "Wu, F. (2021). Fourth title. Journal D, 4, 1-10.\n\n"
        + "Zhou, G. (2015). Never mentioned. Journal E, 5, 1-10.\n"
    )
    issues = _uncited(text)
    assert len(issues) == 1
    message, confidence = issues[0]
    assert message == "In the reference list but possibly never cited: Zhou (2015)."
    assert confidence == "high"
    findings = [f for f in citation_findings(analyse_citations(text)) if "never cited" in f.title]
    assert len(findings) == 1
    assert findings[0].severity == "medium"


def test_every_entry_cited_gives_no_issue() -> None:
    text = (
        BODY
        + "References\n\n"
        + "Smith, J., and Jones, K. (2020). First title. Journal A, 1, 1-10.\n\n"
        + "Lee, A., & Park, B. (2019). Second title. Journal B, 2, 1-10.\n\n"
        + "Brown, C., Green, D., & White, E. (2018). Third title. Journal C, 3, 1-10.\n\n"
        + "Wu, F. (2021). Fourth title. Journal D, 4, 1-10.\n"
    )
    assert _uncited(text) == []
    assert "Reference list: 4 entries with a year." in analyse_citations(text).summary


def test_and_and_ampersand_are_treated_alike() -> None:
    text = (
        "Smith and Jones (2020) showed this; Lee & Park (2019) agree.\n\n"
        "References\n\n"
        "Smith, J. and Jones, K. 2020. First title. Journal A 1: 1-10.\n\n"
        "Lee, A. and Park, B. 2019. Second title. Journal B 2: 1-10.\n"
    )
    assert _uncited(text) == []


def test_initials_first_entries_are_read() -> None:
    text = (
        "As shown before (Smith, 2020; Lee, 2019), this holds.\n\n"
        "References\n\n"
        "J. Smith and K. Jones, A first title, Journal A, vol. 1, 2020.\n\n"
        "A. Lee, A second title, Journal B, vol. 2, 2019.\n\n"
        "P. Quinn, A third title, Journal C, vol. 3, 2017.\n"
    )
    issues = _uncited(text)
    assert [message for message, _ in issues] == [
        "In the reference list but possibly never cited: Quinn (2017)."
    ]


def test_accents_and_case_are_ignored() -> None:
    text = (
        "Incompleteness (Godel, 2020) and logic (LUKASIEWICZ, 2019) are classic, "
        "as is (Alvarez et al., 2018).\n\n"
        "References\n\n"
        "Gödel, K. (2020). On formal systems. Journal A, 1, 1-10.\n\n"
        "Łukasiewicz, J. (2019). Many-valued logic. Journal B, 2, 1-10.\n\n"
        "Álvarez, M., Ruiz, P., & Soto, R. (2018). Third title. Journal C, 3, 1-10.\n"
    )
    assert _uncited(text) == []


def test_accented_citations_match_plain_entries() -> None:
    text = (
        "Incompleteness (Gödel, 2020) and logic (Łukasiewicz, 2019) are classic, "
        "as is (Álvarez et al., 2018).\n\n"
        "References\n\n"
        "Godel, K. (2020). On formal systems. Journal A, 1, 1-10.\n\n"
        "Lukasiewicz, J. (2019). Many-valued logic. Journal B, 2, 1-10.\n\n"
        "Alvarez, M., Ruiz, P., & Soto, R. (2018). Third title. Journal C, 3, 1-10.\n"
    )
    assert _uncited(text) == []


def test_uncited_non_ascii_entry_is_reported_with_medium_confidence() -> None:
    text = (
        "Logic (Łukasiewicz, 2019) and proof (Wu, 2021) are classic.\n\n"
        "References\n\n"
        "Łukasiewicz, J. (2019). Many-valued logic. Journal B, 2, 1-10.\n\n"
        "Wu, F. (2021). Fourth title. Journal D, 4, 1-10.\n\n"
        "Gödel, K. (2020). On formal systems. Journal A, 1, 1-10.\n"
    )
    issues = _uncited(text)
    assert len(issues) == 1
    message, confidence = issues[0]
    assert "Gödel (2020)" in message
    assert confidence == "medium"


def test_year_suffix_distinguishes_entries_at_medium_confidence() -> None:
    text = (
        "Earlier work (Smith, 2020a) and later work (Lee, 2019) agree.\n\n"
        "References\n\n"
        "Smith, J. (2020a). First title. Journal A, 1, 1-10.\n\n"
        "Smith, J. (2020b). Second title. Journal A, 2, 1-10.\n\n"
        "Lee, A. (2019). Third title. Journal B, 3, 1-10.\n"
    )
    issues = _uncited(text)
    assert len(issues) == 1
    message, confidence = issues[0]
    assert "Smith (2020b)" in message
    assert confidence == "medium"


def test_unsuffixed_citation_matches_suffixed_entry() -> None:
    text = (
        "Earlier work (Smith, 2020) and later work (Lee, 2019) agree.\n\n"
        "References\n\n"
        "Smith, J. (2020a). First title. Journal A, 1, 1-10.\n\n"
        "Lee, A. (2019). Third title. Journal B, 3, 1-10.\n"
    )
    assert _uncited(text) == []


def test_et_al_citation_matches_first_author() -> None:
    text = (
        "Many agree (Brown et al., 2018; Wu et al., 2021).\n\n"
        "References\n\n"
        "Brown, C., Green, D., & White, E. (2018). Third title. Journal C, 3, 1-10.\n\n"
        "Wu, F., Xu, G., & Yu, H. (2021). Fourth title. Journal D, 4, 1-10.\n"
    )
    assert _uncited(text) == []


def test_corporate_author_is_low_confidence() -> None:
    text = (
        "Earlier work (Smith, 2020; Lee, 2019) agrees.\n\n"
        "References\n\n"
        "Smith, J. (2020). First title. Journal A, 1, 1-10.\n\n"
        "Lee, A. (2019). Second title. Journal B, 2, 1-10.\n\n"
        "World Health Organization. (2018). Global report on something. Geneva: WHO.\n"
    )
    issues = _uncited(text)
    assert len(issues) == 1
    assert issues[0][1] == "low"
    assert "World Health Organization (2018)" in issues[0][0]


def test_year_mismatch_is_reported_at_medium_confidence() -> None:
    text = (
        "Earlier work (Smith, 2019; Lee, 2019) agrees.\n\n"
        "References\n\n"
        "Smith, J. (2020). First title. Journal A, 1, 1-10.\n\n"
        "Lee, A. (2019). Second title. Journal B, 2, 1-10.\n"
    )
    issues = _uncited(text)
    assert len(issues) == 1
    assert issues[0][1] == "medium"


def test_particle_surnames_match_inverted_entries() -> None:
    text = (
        "As shown (van Dijk, 2019; Lee, 2019), this holds.\n\n"
        "References\n\n"
        "Dijk, A. van (2019). First title. Journal A, 1, 1-10.\n\n"
        "Lee, A. (2019). Second title. Journal B, 2, 1-10.\n"
    )
    assert _uncited(text) == []


def test_entries_without_a_year_are_not_judged() -> None:
    text = (
        "Earlier work (Smith, 2020; Lee, 2019) agrees.\n\n"
        "References\n\n"
        "Smith, J. (2020). First title. Journal A, 1, 1-10.\n\n"
        "Lee, A. (2019). Second title. Journal B, 2, 1-10.\n\n"
        "Quinn, P. Title without any date. Journal C, vol. 3.\n"
    )
    assert _uncited(text) == []


def test_numbered_list_keeps_the_numeric_check() -> None:
    text = (
        "Earlier work [1] and later work [2] agree (Smith, 2020; Lee, 2019).\n\n"
        "References\n\n"
        "[1] Smith, J. (2020). First title. Journal A.\n"
        "[2] Lee, A. (2019). Second title. Journal B.\n"
        "[3] Quinn, P. (2017). Third title. Journal C.\n"
    )
    messages = [message for message, _ in _uncited(text)]
    assert messages == ["In the reference list but never cited: [3]."]


def test_everything_is_low_confidence_when_few_entries_match_at_all() -> None:
    entries = "".join(
        f"Author{chr(65 + n)}, X. (20{10 + n}). Title {n}. Journal, {n}, 1-10.\n\n"
        for n in range(6)
    )
    text = "A claim (Smith, 2020; Lee, 2019) is made.\n\nReferences\n\n" + entries
    issues = _uncited(text)
    assert issues
    assert {confidence for _message, confidence in issues} == {"low"}
