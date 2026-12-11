"""Tests for the landing-page helpers."""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import app  # noqa: E402
from billing.plans import Plan  # noqa: E402
from feedback.findings import Finding, Quote  # noqa: E402


def test_pack_lines_lists_configured_packs_only() -> None:
    plans = [
        Plan("small", "10,000 words", 10000, "price_abc"),
        Plan("large", "50,000 words", 50000, "price_REPLACE_ME"),
        Plan("mid", "20,000 words", 20000, "price_def"),
    ]
    prices = {"price_abc": "£9.00"}
    lines = app.pack_lines(plans, lambda price_id: prices.get(price_id, ""))
    assert lines == ["10,000 words for £9.00", "20,000 words (price shown at checkout)"]


def test_pack_lines_empty_without_configured_packs() -> None:
    plans = [Plan("small", "10,000 words", 10000, "price_REPLACE_WITH_STRIPE_PRICE_ID")]
    assert app.pack_lines(plans, lambda _price_id: "£9.00") == []


def test_sample_report_finds_problems() -> None:
    assert app.sample_report()


def test_try_previews_quote_the_sample_report() -> None:
    findings = app.sample_report()
    citations = app.try_preview("citations", findings)
    assert "pill-high" in citations and "garcia2021" in citations
    sentences = app.try_preview("sentences", findings)
    assert "<mark>the the</mark>" in sentences
    assert "<ins>" in app.try_preview("rewrite", findings)


def test_try_previews_are_empty_without_matching_findings() -> None:
    findings = [Finding("low", "Notation", "Symbols", quotes=(Quote("<x>"),))]
    assert app.try_preview("citations", findings) == ""
    assert app.try_preview("sentences", findings) == ""


def test_every_tab_has_a_page() -> None:
    assert set(app.INFO_PAGES) == set(app.INFO_RENDERERS)
