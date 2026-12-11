"""HTML diff rendering helpers."""

from __future__ import annotations

import difflib
from html import escape


def diff_highlight(original: str, rewritten: str) -> str:
    """Return HTML marking word-level deletions with ``<del>`` and insertions with ``<ins>``.

    All manuscript text is escaped, so the result is safe to render as HTML.
    """
    result = []
    for token in difflib.ndiff(original.split(), rewritten.split()):
        word = escape(token[2:])
        if token.startswith("- "):
            result.append(f"<del>{word}</del>")
        elif token.startswith("+ "):
            result.append(f"<ins>{word}</ins>")
        elif token.startswith("  "):
            result.append(word)
    return " ".join(result)
