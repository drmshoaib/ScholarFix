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


def test_example_findings_prefers_quotes_and_one_per_severity() -> None:
    quoted = Finding("medium", "Clarity", "Long sentence", quotes=(Quote("A long sentence."),))
    findings = [
        Finding("high", "Citations", "Missing reference"),
        Finding("medium", "Citations", "Uncited reference"),
        quoted,
        Finding("low", "Clarity", "Acronyms"),
    ]
    chosen = app.example_findings(findings)
    titles = [finding.title for finding in chosen]
    assert titles == ["Missing reference", "Long sentence", "Acronyms"]


def test_sample_report_finds_problems() -> None:
    findings = app.sample_report()
    assert findings
    assert len(app.example_findings(findings)) == min(3, len(findings))
