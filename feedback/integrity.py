"""Deterministic integrity checks on the manuscript as a whole.

Each check is explainable and states its evidence:

=====================================  ==========================================
Check                                  Module
=====================================  ==========================================
Figure, table and equation references  ``feedback.figure_checker``
Caption numbering (gaps, duplicates)   ``feedback.figure_checker``
Malformed DOIs                         ``feedback.reference_integrity``
Duplicate references                   ``feedback.reference_integrity``
Reference formatting consistency       ``feedback.reference_integrity``
Spelling consistency                   ``feedback.spelling_checker``
=====================================  ==========================================

Retracted references need Crossref and are checked with the other online
lookups in ``feedback.reference_checker``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from feedback.citation_checker import split_reference_list
from feedback.figure_checker import latex_findings, plain_text_findings
from feedback.findings import Finding
from feedback.reference_integrity import reference_integrity_findings
from feedback.spelling_checker import spelling_findings

if TYPE_CHECKING:
    from parsers.quality import ExtractionQuality

SOURCE_KINDS = ("pdf", "docx", "tex")


def integrity_findings(
    text: str,
    check_text: str | None = None,
    source_kind: str = "pdf",
    bib_text: str = "",
    quality: ExtractionQuality | None = None,
) -> list[Finding]:
    """Run the integrity checks.

    ``text`` is the extracted plain text. ``check_text`` is the LaTeX source
    for a .tex upload (otherwise the same as ``text``). ``source_kind`` is
    ``"pdf"``, ``"docx"`` or ``"tex"``. ``quality`` is the extraction rating:
    with a poor rating the plain-text figure checks are skipped, because they
    depend on captions surviving extraction.
    """
    check_text = text if check_text is None else check_text
    body, _references = split_reference_list(text)
    findings: list[Finding] = []

    if source_kind == "tex":
        incomplete = bool(quality and quality.metrics.get("missing_inputs"))
        findings.extend(latex_findings(check_text, incomplete=incomplete))
    elif not (quality and quality.level == "poor"):
        findings.extend(plain_text_findings(body, source_kind))

    findings.extend(reference_integrity_findings(text, check_text, source_kind, bib_text))
    findings.extend(spelling_findings(body))
    return findings
