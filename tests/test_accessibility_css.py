"""Checks on the style sheet that guard accessibility: text contrast and visible focus."""

from __future__ import annotations

import re
from pathlib import Path

CSS = (Path(__file__).resolve().parents[1] / "assets" / "style.css").read_text(encoding="utf-8")

# Text rule -> background it is drawn on. Every pair must meet WCAG AA (4.5:1) for body text.
# The dark bands are a gradient from #0a0f2c with a violet glow of #7c3aed at 55% opacity, so
# #7c3aed is lighter than any point of them and stands in as their worst case.
TEXT_ON_BACKGROUND = {
    ".upload-note": "#ffffff",
    ".doc-meta": "#f5f4fc",
    ".finding-location": "#f9fafb",
    ".finding-confidence": "#ffffff",
    ".tool-status": "#ffffff",
    ".note": "#ffffff",
    "footer": "#0a0f2c",
    ".fb-prompt": "#ffffff",
    ".nav-links a": "#7c3aed",
    ".hero-text": "#7c3aed",
    ".page-lead": "#7c3aed",
    ".trust": "#7c3aed",
    ".eyebrow": "#f5f4fc",
    ".sec-head p": "#f5f4fc",
    ".card-text": "#ffffff",
    ".try-text": "#ffffff",
    ".panel-label": "#ffffff",
    ".metric-label": "#ffffff",
    ".finding-category": "#f2f4f7",
    ".pill-high": "#fee4e2",
    ".pill-medium": "#fef0c7",
    ".pill-low": "#d1e9ff",
    ".verdict-high": "#fef3f2",
    ".verdict-medium": "#fffaeb",
    ".verdict-clear": "#ecfdf3",
}


def luminance(colour: str) -> float:
    channels = [int(colour.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def rule_colour(selector: str) -> str:
    """The text colour set by the first rule whose selector list contains ``selector``."""
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", CSS):
        selectors = [part.strip() for part in match.group(1).split(",")]
        colour = re.search(r"(?<![-\w])color:\s*(#[0-9a-fA-F]{6})", match.group(2))
        if selector in selectors and colour:
            return colour.group(1)
    raise AssertionError(f"no colour found for {selector}")


def test_text_colours_meet_wcag_aa() -> None:
    for selector, background in TEXT_ON_BACKGROUND.items():
        ratio = contrast(rule_colour(selector), background)
        assert ratio >= 4.5, f"{selector} has contrast {ratio:.2f}"


def test_controls_have_a_visible_focus_ring() -> None:
    assert re.search(r"button:focus-visible[^{]*\{[^}]*outline:\s*3px solid", CSS)
    assert re.search(r"a:focus-visible", CSS)


def test_example_cards_show_focus_on_the_card_not_the_invisible_button() -> None:
    assert re.search(
        r'\[class\*="st-key-try_"\]:has\(button:focus-visible\)\s*\{[^}]*outline:\s*3px solid',
        CSS,
    )


def test_gradient_headline_stays_visible_in_forced_colours() -> None:
    assert "forced-colors: active" in CSS and "CanvasText" in CSS


def test_workspace_top_bar_wraps_on_a_phone() -> None:
    """ACC-12: at 375 px the name takes its own line, so the buttons cannot cover it."""
    match = re.search(r"@media \(max-width: 420px\)\s*\{(.*?)\n\}\n", CSS, flags=re.DOTALL)
    assert match, "no rule for narrow phones"
    block = match.group(1)
    assert ".st-key-topbar:not(:has(.nav))" in block
    assert re.search(r"flex-wrap:\s*wrap", block)
    assert re.search(r"\[data-testid=\"stColumn\"\]:first-child\s*\{[^}]*flex:\s*0 0 100%", block)
