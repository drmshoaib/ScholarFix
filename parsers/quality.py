"""How far the extracted text can be trusted.

Every check reads extracted text, so a badly extracted file produces findings
about problems the manuscript does not have. This module rates the extraction
as good, fair or poor, with reasons in plain language, so that the report can
say so and soften what it cannot stand behind.

The signals are deliberately simple and each one is explained:

- little text per page, or pages that are mostly image (scanned pages);
- a high share of characters that are neither letters nor spaces;
- replacement characters and private-use glyphs (encoding problems);
- words with letters missing where a ligature was (``de ned`` for ``defined``);
- letter-spaced words (``A B S T R A C T``) and runs of one-letter fragments;
- two-column pages whose reading order could not be settled;
- LaTeX files that include other files that were not uploaded.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

GOOD = "good"
FAIR = "fair"
POOR = "poor"
LEVELS = (GOOD, FAIR, POOR)

# Fragments left when a ligature glyph has no text mapping ("de ned", "signi cant").
_LIGATURE_LOSS_RE = re.compile(
    r"\b(?:de ned|de ne|de nes|de nition|de nitions|speci c|speci cally|speci ed|signi cant"
    r"|signi cantly|e cient|e ciency|e ciently|di erent|di erence|di erences|di erential"
    r"|e ect|e ects|o ce|su cient|su ciently|coe cient|coe cients|in uence|uni ed"
    r"|identi ed|classi cation|modi ed|veri ed|con guration|con dence|re ect|re ects"
    r"|re ection|pro le|pro les|bene t|bene ts|eld|elds|rst|nal|nally)\b"
)
_LETTER_SPACED_RE = re.compile(r"(?<!\S)(?:[^\W\d_] ){4,}[^\W\d_](?!\S)")
_GARBAGE_RE = re.compile(r"[�-\x00-\x08\x0b\x0c\x0e-\x1f]")
_WORD_RE = re.compile(r"[^\W\d_]+")
_COMMON_SINGLE_LETTERS = {"a", "A", "I"}


@dataclass(frozen=True)
class ExtractionQuality:
    """A rating of the extracted text, with the reasons for it."""

    level: str = GOOD
    reasons: tuple[str, ...] = ()
    source: str = ""
    metrics: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def is_good(self) -> bool:
        """Whether findings can be presented without a caveat."""
        return self.level == GOOD

    def summary(self) -> str:
        """One plain sentence for the report."""
        if self.level == GOOD:
            return "The text was read cleanly from the file."
        if self.level == FAIR:
            return "Parts of the text may not have been read correctly from the file."
        return "The text could not be read reliably from the file."

    def to_dict(self) -> dict:
        """Plain-dictionary form, for session storage."""
        return {
            "level": self.level,
            "reasons": list(self.reasons),
            "source": self.source,
            "metrics": dict(self.metrics),
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> ExtractionQuality:
        """Rebuild from ``to_dict`` output; anything unreadable gives a good rating."""
        data = data or {}
        level = data.get("level", GOOD)
        return cls(
            level=level if level in LEVELS else GOOD,
            reasons=tuple(str(reason) for reason in data.get("reasons", ())),
            source=str(data.get("source", "")),
            metrics=dict(data.get("metrics", {})),
        )


def _worse(level: str, other: str) -> str:
    return level if LEVELS.index(level) >= LEVELS.index(other) else other


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def text_signals(text: str) -> dict:
    """Measurements of the text that do not depend on the file format."""
    visible = [char for char in text if not char.isspace()]
    letters = sum(char.isalpha() for char in visible)
    words = _WORD_RE.findall(text)
    single = sum(len(word) == 1 and word not in _COMMON_SINGLE_LETTERS for word in words)
    return {
        "characters": len(visible),
        "words": len(words),
        "non_letter_share": round(1 - letters / len(visible), 3) if visible else 0.0,
        "garbage_characters": len(_GARBAGE_RE.findall(text)),
        "ligature_losses": len(_LIGATURE_LOSS_RE.findall(text)),
        "letter_spaced_runs": len(_LETTER_SPACED_RE.findall(text)),
        "single_letter_share": round(single / len(words), 3) if words else 0.0,
    }


def _assess_text(signals: dict, reasons: list[str]) -> str:
    level = GOOD
    characters = signals["characters"]
    if characters == 0:
        reasons.append("No text was found in the file.")
        return POOR

    garbage = signals["garbage_characters"] / characters
    if garbage > 0.01:
        level = POOR
        reasons.append(
            "Many characters could not be decoded, which usually means the file's fonts "
            "do not map to readable text."
        )
    elif garbage > 0.001:
        level = FAIR
        reasons.append("Some characters could not be decoded.")

    share = signals["non_letter_share"]
    if share > 0.5:
        level = _worse(level, POOR)
        reasons.append(
            f"Only {1 - share:.0%} of the characters are letters, so much of what was read "
            "is symbols, numbers or fragments."
        )
    elif share > 0.35:
        level = _worse(level, FAIR)
        reasons.append(
            f"{share:.0%} of the characters are not letters, more than in typical prose."
        )

    losses = signals["ligature_losses"]
    per_thousand_words = 1000 * losses / max(signals["words"], 1)
    if losses >= 3 and per_thousand_words > 5:
        level = _worse(level, POOR)
        reasons.append(
            f"Letters such as “fi” and “ff” are missing from words "
            f"({losses} cases, for example “de ned” for “defined”)."
        )
    elif losses >= 3:
        level = _worse(level, FAIR)
        reasons.append(
            f"Letters such as “fi” are missing from some words ({losses} cases)."
        )

    if signals["letter_spaced_runs"] >= 3:
        level = _worse(level, FAIR)
        reasons.append(
            f"{_plural(signals['letter_spaced_runs'], 'word')} came out letter by letter "
            "(“A B S T R A C T”)."
        )
    single = signals["single_letter_share"]
    if single > 0.2:
        level = _worse(level, POOR)
        reasons.append(
            f"{single:.0%} of the words are single letters, so words or equations were "
            "broken up when the text was read."
        )
    elif single > 0.1:
        level = _worse(level, FAIR)
        reasons.append(
            f"{single:.0%} of the words are single letters, as happens when equations or "
            "broken words are read as text."
        )
    return level


def assess_pdf(text: str, pages: list, repeated_lines_removed: int = 0) -> ExtractionQuality:
    """Rate text extracted from a PDF. ``pages`` are ``parsers.pdf_parser.PdfPage`` records."""
    signals = text_signals(text)
    reasons: list[str] = []
    level = _assess_text(signals, reasons)

    count = len(pages)
    scanned = [
        page.number for page in pages if page.characters < 50 and page.image_coverage > 0.5
    ]
    sparse = [page.number for page in pages if page.characters < 200]
    uncertain = [page.number for page in pages if page.column_order_uncertain]
    two_column = sum(page.columns == 2 for page in pages)

    if count and len(scanned) >= max(1, 0.5 * count):
        level = POOR
        reasons.append(
            f"{_plural(len(scanned), 'page')} of {count} look like scanned images with no "
            "text layer, so their text was not read."
        )
    elif scanned:
        level = _worse(level, FAIR)
        listed = ", ".join(str(number) for number in scanned[:8])
        reasons.append(
            f"{'Page' if len(scanned) == 1 else 'Pages'} {listed} "
            f"{'looks' if len(scanned) == 1 else 'look'} like scanned images; any text on "
            f"{'it' if len(scanned) == 1 else 'them'} was not read."
        )

    if count >= 2 and signals["characters"] / count < 300 and len(sparse) > 0.5 * count:
        level = _worse(level, POOR)
        reasons.append(
            f"Very little text was found: about {signals['characters'] // count:,} characters "
            "per page, where a page of a manuscript usually has 2,000 or more."
        )

    if uncertain and len(uncertain) >= max(1, 0.2 * max(two_column, 1)):
        level = _worse(level, FAIR)
        reasons.append(
            f"The reading order of the two columns was uncertain on "
            f"{_plural(len(uncertain), 'page')}, so some lines may be out of order."
        )

    metrics = {
        **signals,
        "pages": count,
        "two_column_pages": two_column,
        "scanned_pages": len(scanned),
        "uncertain_column_pages": len(uncertain),
        "repeated_lines_removed": repeated_lines_removed,
    }
    return ExtractionQuality(level=level, reasons=tuple(reasons), source="pdf", metrics=metrics)


def assess_docx(text: str) -> ExtractionQuality:
    """Rate text extracted from a Word file."""
    signals = text_signals(text)
    reasons: list[str] = []
    level = _assess_text(signals, reasons)
    return ExtractionQuality(level=level, reasons=tuple(reasons), source="docx", metrics=signals)


def assess_tex(
    text: str,
    missing_inputs: list[str] | tuple[str, ...] = (),
    used_fallback: bool = False,
    decoding_problems: bool = False,
) -> ExtractionQuality:
    """Rate text extracted from a LaTeX file."""
    signals = text_signals(text)
    reasons: list[str] = []
    level = GOOD
    if signals["characters"] == 0:
        level = POOR
        reasons.append("No text was found in the file.")
    if missing_inputs:
        level = _worse(level, FAIR)
        shown = ", ".join(missing_inputs[:6])
        more = f" and {len(missing_inputs) - 6} more" if len(missing_inputs) > 6 else ""
        reasons.append(
            f"The file includes other files that were not uploaded ({shown}{more}). Their "
            "text, citations and labels were not checked, so some counts may be incomplete."
        )
    if used_fallback:
        level = _worse(level, FAIR)
        reasons.append(
            "Part of the LaTeX could not be parsed (for example unbalanced braces), so a "
            "simpler conversion was used."
        )
    if decoding_problems:
        level = _worse(level, FAIR)
        reasons.append("The file is not valid UTF-8, so some accented characters may be wrong.")
    metrics = {**signals, "missing_inputs": list(missing_inputs)}
    return ExtractionQuality(level=level, reasons=tuple(reasons), source="tex", metrics=metrics)
