"""Word-level diff helpers."""

from __future__ import annotations

import difflib
from html import escape


def word_diff(original: str, rewritten: str) -> list[tuple[str, str]]:
    """Compare two texts word by word.

    Returns ``(operation, text)`` segments in reading order, where the
    operation is ``"equal"``, ``"delete"`` or ``"insert"``. Runs of whitespace
    are treated as single spaces.
    """
    before, after = original.split(), rewritten.split()
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    segments = []
    for tag, a_start, a_end, b_start, b_end in matcher.get_opcodes():
        if tag == "equal":
            segments.append(("equal", " ".join(before[a_start:a_end])))
            continue
        if a_end > a_start:
            segments.append(("delete", " ".join(before[a_start:a_end])))
        if b_end > b_start:
            segments.append(("insert", " ".join(after[b_start:b_end])))
    return segments


def diff_highlight(original: str, rewritten: str) -> str:
    """Return HTML marking deletions with ``<del>`` and insertions with ``<ins>``.

    All manuscript text is escaped, so the result is safe to render as HTML.
    """
    wrappers = {"equal": "{}", "delete": "<del>{}</del>", "insert": "<ins>{}</ins>"}
    segments = word_diff(original, rewritten)
    return " ".join(wrappers[operation].format(escape(text)) for operation, text in segments)
