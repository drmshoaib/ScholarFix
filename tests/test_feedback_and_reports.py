"""Tests for feedback checks, findings, diff rendering, and report helpers."""

from __future__ import annotations

from feedback.citation_checker import analyse_citations, check_citations
from feedback.findings import (
    SEVERITIES,
    Finding,
    Quote,
    acronym_finding,
    build_findings,
    count_by_severity,
    long_sentence_finding,
    repeated_word_finding,
)
from feedback.math_checker import check_math_definitions
from reports.report_generator import generate_markdown_report
from utils.diff_utils import diff_highlight

LONG_SENTENCE = (
    "Although box models have been used for decades to describe exchange because they are "
    "simple to calibrate and cheap to run, their parameters are rarely reported with "
    "uncertainties, which makes it difficult to compare results between sites or to decide "
    "whether a change is real."
)
PAPER = (
    "Abstract\n"
    "We fit the the model with MCMC and cite [1] and [4].\n\n"
    "1. Introduction\n"
    f"{LONG_SENTENCE} MCMC is cheap.\n\n"
    "References\n[1] A.\n[2] B.\n"
)


def test_citation_checker_detects_common_patterns(manuscript_text: str) -> None:
    assert any("Numeric citation" in issue for issue in check_citations(manuscript_text))
    assert any(
        "LaTeX citation" in issue for issue in check_citations("See \\cite{doe2025}.")
    )


def test_citation_checker_reports_absence() -> None:
    assert check_citations("No references in this paragraph.") == ["No citations found."]


def test_math_checker_detects_defined_notation(manuscript_text: str) -> None:
    issues = check_math_definitions(manuscript_text)

    assert issues == ["Math expressions detected; no obvious definition issue found."]


def test_math_checker_warns_when_definition_marker_missing() -> None:
    issues = check_math_definitions("The model uses $x_i$ throughout the paper.")

    assert issues == [
        "Mathematical notation detected; verify variables are defined near first use."
    ]


def test_long_sentence_finding_quotes_sentence_and_section() -> None:
    finding = long_sentence_finding(PAPER)

    assert finding is not None
    assert finding.title == "1 sentence longer than 40 words"
    assert finding.quotes[0].text.startswith("Although box models")
    assert finding.quotes[0].location.startswith("Introduction")
    assert long_sentence_finding("Short. Sentences. Only.") is None


def test_repeated_word_finding() -> None:
    finding = repeated_word_finding(PAPER)

    assert finding is not None
    assert "the the" in finding.quotes[0].text
    assert repeated_word_finding("We know that that is true.") is None


def test_acronym_finding_respects_definitions_and_headings() -> None:
    assert "MCMC" in acronym_finding(PAPER).detail
    assert acronym_finding("Markov chain Monte Carlo (MCMC) is used. MCMC is cheap.") is None
    assert acronym_finding("RESULTS\nSome text.\nRESULTS\nMore text.") is None


def test_build_findings_orders_by_severity() -> None:
    findings = build_findings(PAPER, analyse_citations(PAPER), [])

    severities = [SEVERITIES.index(finding.severity) for finding in findings]
    assert severities == sorted(severities)
    assert findings[0].title == "Citations with no matching reference"
    assert "[4]" in findings[0].detail
    counts = count_by_severity(findings)
    assert counts["high"] == 1
    assert sum(counts.values()) == len(findings)


def test_build_findings_carries_math_warning() -> None:
    warning = check_math_definitions("The model uses $x_i$ throughout the paper.")
    findings = build_findings("Plain prose.", analyse_citations("Plain prose."), warning)

    assert [finding.category for finding in findings] == ["Notation"]


def test_diff_highlight_escapes_html_and_marks_changes() -> None:
    html = diff_highlight("<script> old", "<script> new")

    assert "&lt;script&gt;" in html
    assert "<script>" not in html
    assert "<del>old</del>" in html
    assert "<ins>new</ins>" in html


def test_markdown_report_groups_findings() -> None:
    findings = [
        Finding(
            severity="high",
            category="Citations",
            title="Citations with no matching reference",
            detail="Cited but not in the reference list: [4].",
            suggestion="Add the missing references.",
        ),
        Finding(
            severity="low",
            category="Clarity",
            title="1 sentence longer than 40 words",
            quotes=(Quote(text="A very long sentence.", location="Introduction"),),
        ),
    ]
    report = generate_markdown_report("paper.pdf", findings, ["Numeric citations: 2."], "Better.")

    assert report.startswith("# ScholarFix manuscript report")
    assert "**Document:** paper.pdf" in report
    assert report.index("## Fix before submitting (1)") < report.index("## Suggestions (1)")
    assert "> A very long sentence. (Introduction)" in report
    assert "## Suggested rewrite" in report


def test_markdown_report_without_findings() -> None:
    report = generate_markdown_report("paper.pdf", [])

    assert "No issues were found" in report
