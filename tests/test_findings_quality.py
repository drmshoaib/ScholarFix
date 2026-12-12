"""Extraction quality in the findings, confidence, and the undefined-acronym check."""

from __future__ import annotations

import pytest

from feedback.citation_checker import analyse_citations
from feedback.findings import (
    CONFIDENCE_LABELS,
    EXTRACTION_CATEGORY,
    Finding,
    acronym_finding,
    apply_extraction_quality,
    build_findings,
    latex_defined_acronyms,
)
from parsers.quality import ExtractionQuality

MISSING_CITATION = "As shown [1] and [2].\n\nReferences\n[1] A. Author, A title, 2020.\n"


def _quality(level: str, source: str = "pdf") -> ExtractionQuality:
    return ExtractionQuality(level, ("Some text was lost.",), source, {})


def test_findings_default_to_high_confidence() -> None:
    finding = Finding(severity="low", category="Clarity", title="t", detail="d")

    assert finding.confidence == "high"
    assert set(CONFIDENCE_LABELS) == {"high", "medium", "low"}


def test_good_extraction_changes_nothing() -> None:
    report = analyse_citations(MISSING_CITATION)

    plain = build_findings(MISSING_CITATION, report)
    rated = build_findings(MISSING_CITATION, report, quality=_quality("good"))

    assert plain == rated
    assert plain[0].severity == "high"


@pytest.mark.parametrize(("level", "confidence"), [("fair", "medium"), ("poor", "low")])
def test_imperfect_extraction_softens_high_findings(level: str, confidence: str) -> None:
    report = analyse_citations(MISSING_CITATION)

    findings = build_findings(MISSING_CITATION, report, quality=_quality(level))

    assert findings[0].category == EXTRACTION_CATEGORY
    assert findings[0].severity == "medium"
    assert "Word or LaTeX" in findings[0].suggestion
    citation = next(finding for finding in findings if finding.category == "Citations")
    assert citation.severity == "medium"
    assert citation.confidence == confidence
    assert "not read cleanly" in citation.detail
    assert not [finding for finding in findings if finding.severity == "high"]


def test_poor_extraction_lowers_medium_clarity_findings() -> None:
    clarity = Finding(severity="medium", category="Clarity", title="Long sentences", detail="d")
    citation = Finding(severity="medium", category="Citations", title="Uncited", detail="d")

    fair = apply_extraction_quality([clarity, citation], _quality("fair"))
    poor = apply_extraction_quality([clarity, citation], _quality("poor"))

    assert [finding.severity for finding in fair[1:]] == ["medium", "medium"]
    assert [finding.severity for finding in poor[1:]] == ["low", "medium"]


def test_extraction_advice_depends_on_the_file_type() -> None:
    tex = apply_extraction_quality([], _quality("fair", "tex"))[0]
    docx = apply_extraction_quality([], _quality("fair", "docx"))[0]

    assert "included files" in tex.suggestion
    assert "LaTeX" in docx.suggestion


# ---------------------------------------------------------------------------
# Undefined acronyms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Abstract\nWe use the finite element method (FEM). The FEM is fast and FEM is cheap.",
        "Abstract\nThe Synthetic Ocean Model (hereafter SOM) is used. SOM runs. SOM again.",
        "Abstract\nThe model, called SOM, runs. SOM is cheap.",
        "Abstract\nThe model (SOM; Smith 2020) runs. SOM is cheap.",
        "Abstract\nIt uses ABC twice: ABC.\n\nAbbreviations\nABC: a b c\n",
        "Abstract\nIn Phase II and Phase II again, part IV and IV.",
        "ABSTRACT\nINTRODUCTION AND METHODS\nText.\nRESULTS AND DISCUSSION\nMore text.",
        "Abstract\nText.\n\nAcknowledgements\nWe thank NERC and NERC, and EPSRC and EPSRC.\n",
        "Abstract\nContact ABC@XYZ.ORG or ABC@XYZ.ORG; see https://EXAMPLE.ORG/ABC twice.",
        "Abstract\nThe mean and SD, the 95% CI and CI, DNA and DNA, GPS and GPS, UTC and UTC.",
        "J. SMITH AND K. JONES\nUniversity of Synthesis, UK\n\nAbstract\nPlain text. More text.",
    ],
)
def test_acronyms_that_are_defined_or_not_acronyms_are_left_alone(text: str) -> None:
    assert acronym_finding(text) is None


def test_undefined_acronyms_are_reported_with_medium_confidence() -> None:
    text = "Abstract\nWe use the XYZ approach. The XYZ approach works and QQQ also.\nQQQ again."

    finding = acronym_finding(text)

    assert finding.severity == "low"
    assert finding.confidence == "medium"
    assert "QQQ, XYZ" in finding.detail


def test_latex_glossary_definitions_count() -> None:
    source = r"\newacronym{som}{SOM}{Synthetic Ocean Model} \DeclareAcronym{xyz}{short=XYZ}"

    assert latex_defined_acronyms(source) == {"SOM", "XYZ"}
    assert acronym_finding("Abstract\nSOM and SOM, XYZ and XYZ.", {"SOM", "XYZ"}) is None
