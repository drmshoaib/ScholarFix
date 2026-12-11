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


_NOT_PROSE_SECTIONS = {
    "keywords", "references", "bibliography", "acknowledgements", "acknowledgments",
}  # fmt: skip


def list_sections(text: str) -> list[tuple[str, str]]:
    """Sections of plain manuscript text as ``(name, body)``, in document order.

    Only headings with a recognised name are found. The reference list,
    keywords and acknowledgements are left out.
    """
    headings = [m for m in _HEADING_RE.finditer(text) if m.group("name")[0].isupper()]
    sections = []
    for index, match in enumerate(headings):
        name = match.group("name").strip()
        start = match.start("inline") if match.group("inline") else match.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        body = text[start:end].strip()
        if body and name.lower() not in _NOT_PROSE_SECTIONS:
            sections.append((name.capitalize(), body))
    return sections


_LATEX_SECTION_RE = re.compile(r"\\section\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}")
_LATEX_ABSTRACT_RE = re.compile(r"\\begin\{abstract\}(.*?)\\end\{abstract\}", flags=re.DOTALL)
_LATEX_BACK_MATTER_RE = re.compile(
    r"\\begin\{thebibliography\}|\\bibliography\s*\{|\\printbibliography|\\end\{document\}"
)


def latex_body(source: str) -> str:
    """LaTeX source between ``\\begin{document}`` and the bibliography."""
    start = source.find("\\begin{document}")
    body = source[start + len("\\begin{document}") :] if start != -1 else source
    back_matter = _LATEX_BACK_MATTER_RE.search(body)
    return body[: back_matter.start()] if back_matter else body


def latex_sections(source: str) -> list[tuple[str, str]]:
    """Sections of LaTeX source as ``(title, body)``, with the abstract first if present."""
    body = latex_body(source)
    sections = []
    abstract = _LATEX_ABSTRACT_RE.search(body)
    if abstract and abstract.group(1).strip():
        sections.append(("Abstract", abstract.group(1).strip()))

    headings = list(_LATEX_SECTION_RE.finditer(body))
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        text = body[match.end() : end].strip()
        title = match.group(1).strip()
        if text and title.lower() not in _NOT_PROSE_SECTIONS:
            sections.append((title, text))
    return sections
