"""Tests for the one-line verdict at the top of the report."""

from __future__ import annotations

import app


def test_verdict_leads_with_what_must_be_fixed() -> None:
    assert app.verdict({"high": 1, "medium": 3, "low": 1}) == (
        "high",
        "1 thing to fix before you submit, and 4 more worth a look.",
    )
    assert app.verdict({"high": 2, "medium": 0, "low": 0}) == (
        "high",
        "2 things to fix before you submit.",
    )


def test_verdict_without_serious_findings() -> None:
    assert app.verdict({"high": 0, "medium": 0, "low": 1}) == (
        "medium",
        "Nothing that must be fixed before you submit. 1 point is worth a look.",
    )
    tone, text = app.verdict({"high": 0, "medium": 0, "low": 0})
    assert tone == "clear" and text.startswith("No issues found.")


def test_brand_mark_is_an_inline_image() -> None:
    assert app.brand_mark().startswith('<img class="brand-mark" src="data:image/png;base64,')
