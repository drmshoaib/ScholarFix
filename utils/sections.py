"""Heuristic section extraction for manuscript text."""

from __future__ import annotations

import re

SECTION_NAMES = (
    "abstract",
    "keywords",
    "introduction",
    "background",
    "related work",
    "literature review",
    "materials and methods",
    "methodology",
    "methods",
    "results and discussion",
    "results",
    "discussion",
    "conclusions",
    "conclusion",
    "acknowledgements",
    "acknowledgments",
    "references",
    "bibliography",
)

# A heading is a line holding only an optional number, a known section name and
# optional punctuation, or a run-in heading such as "Abstract: We study ...".
_HEADING_RE = re.compile(
    r"^[ \t]*(?:§+[ \t]*)?(?:(?:\d+(?:\.\d+)*|[IVX]+)\.?[ \t]+)?"
    r"(?P<name>"
    + "|".join(re.escape(name) for name in sorted(SECTION_NAMES, key=len, reverse=True))
    + r")[ \t]*(?:[.:][ \t]*(?P<inline>\S.*)?)?[ \t\r]*$",
    flags=re.IGNORECASE | re.MULTILINE,
)


def extract_section(text: str, scope: str, max_chars: int = 3000) -> tuple[str, bool]:
    """Return the excerpt for ``scope`` and whether its heading was found.

    ``scope`` is ``"full"`` or a section name such as ``"abstract"``. When the
    heading is not found the start of the document is returned instead.
    """
    fallback = text.strip()[:max_chars]
    if scope == "full":
        return fallback, True

    headings = [m for m in _HEADING_RE.finditer(text) if m.group("name")[0].isupper()]
    for index, match in enumerate(headings):
        if match.group("name").lower() != scope.lower():
            continue
        start = match.start("inline") if match.group("inline") else match.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[start:end].strip()
        if body:
            return body[:max_chars], True

    return fallback, False


def section_at(text: str, offset: int) -> str | None:
    """Name of the section containing ``offset``, or ``None`` before the first heading."""
    name = None
    for match in _HEADING_RE.finditer(text):
        if match.start() > offset:
            break
        if match.group("name")[0].isupper():
            name = match.group("name").strip().capitalize()
    return name
