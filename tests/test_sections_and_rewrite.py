"""Tests for section extraction and rewrite error handling."""

from __future__ import annotations

import pytest

from utils.sections import extract_section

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


def test_rewrite_failure_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("openai")
    from feedback.ai_suggestions import RewriteError, suggest_rewording

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(RewriteError):
        suggest_rewording("Some text to rewrite.")
