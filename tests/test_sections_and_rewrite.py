"""Tests for section extraction and rewrite error handling."""

from __future__ import annotations

import pytest

from utils.sections import extract_section, section_at

PAPER = (
    "A Study of Clarity\n\n"
    "Abstract\n"
    "We study clarity in academic writing.\n\n"
    "1. Introduction\n"
    "Clarity matters. The introduction of notation is discussed below.\n\n"
    "2 Methods\n"
    "We measure sentence length.\n"
)


def test_extract_section_returns_named_section() -> None:
    abstract, found = extract_section(PAPER, "abstract")
    assert found
    assert abstract == "We study clarity in academic writing."

    introduction, found = extract_section(PAPER, "introduction")
    assert found
    assert introduction.startswith("Clarity matters.")
    assert "sentence length" not in introduction


def test_extract_section_handles_run_in_heading() -> None:
    text, found = extract_section("Abstract: We study clarity.\n\nIntroduction\nBody.", "abstract")

    assert found
    assert text == "We study clarity."


def test_extract_section_falls_back_to_document_start() -> None:
    text, found = extract_section("No headings here. Just prose.", "introduction", max_chars=10)

    assert not found
    assert text == "No heading"


def test_extract_section_full_respects_limit() -> None:
    text, found = extract_section(PAPER, "full", max_chars=18)

    assert found
    assert text == "A Study of Clarity"


def test_section_at_names_enclosing_section() -> None:
    assert section_at(PAPER, PAPER.index("Clarity matters")) == "Introduction"
    assert section_at(PAPER, PAPER.index("sentence length")) == "Methods"
    assert section_at(PAPER, 0) is None


def test_sample_manuscript_produces_findings() -> None:
    pytest.importorskip("pylatexenc")
    from pathlib import Path

    from feedback.citation_checker import analyse_citations
    from feedback.findings import build_findings
    from parsers import extract_document

    sample = Path(__file__).resolve().parents[1] / "assets" / "sample_manuscript.tex"
    text, source = extract_document(sample.name, sample.read_bytes())
    titles = [finding.title for finding in build_findings(text, analyse_citations(source))]

    assert "Citations with no matching reference" in titles
    assert "References that are never cited" in titles
    assert any("longer than 40 words" in title for title in titles)
    assert "1 repeated word" in titles


def test_rewrite_failure_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("openai")
    from feedback.ai_suggestions import RewriteError, suggest_rewording

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(RewriteError):
        suggest_rewording("Some text to rewrite.")
