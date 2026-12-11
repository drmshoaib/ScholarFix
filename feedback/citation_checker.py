"""Citation extraction and reconciliation against the reference list.

Three citation forms are recognised: numeric (``[1]``, ``[2, 5]``, ``[3-7]``),
LaTeX (``\\cite`` and its natbib/biblatex variants) and author-year
(``(Smith et al., 2020; Doe, 2021)``, ``Smith and Jones (2020)``). Each is
reconciled with what the manuscript offers: a numbered reference list, a
``thebibliography`` block, the reference-list text, or an uploaded ``.bib`` file.

The checks are heuristics over extracted text. They report what to look at;
they do not certify a bibliography.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from bibtex.bib_matcher import (
    extract_bib_resources,
    extract_bibitem_keys,
    extract_cite_keys,
    find_entry,
    match_bibliography,
    match_keys,
    parse_bibtex,
)

_MAX_REFERENCE_NUMBER = 999
_MAX_RANGE_SPAN = 50

_NUMERIC_RE = re.compile(r"\[(\d{1,3}(?:\s*[-–—,;]\s*\d{1,3})*)\]")
_LATEX_OPTIONAL_ARG_RE = re.compile(r"\\(?:\\|[A-Za-z@]+\*?)(?:\s*\[[^\]]*\])+")

_REFERENCE_HEADING_RE = re.compile(
    r"^[ \t]*(?:§+[ \t]*)?(?:(?:\d+|[IVX]+)\.?[ \t]+)?"
    r"(?:references|reference list|bibliography|works cited|literature cited)"
    r"[ \t]*:?[ \t\r]*$",
    flags=re.IGNORECASE | re.MULTILINE,
)
_FIRST_BRACKET_ENTRY_RE = re.compile(r"^[ \t]*\[1\][ \t]+\S", flags=re.MULTILINE)
_BRACKET_ENTRY_RE = re.compile(r"^[ \t]*\[(\d{1,3})\]", flags=re.MULTILINE)
_DOTTED_ENTRY_RE = re.compile(r"^[ \t]*(\d{1,3})[.)][ \t]+\S", flags=re.MULTILINE)

_YEAR = r"(?:1[89]|20)\d{2}[a-z]?"
_NAME = r"(?:(?:van|von|de|del|der|den|la|le|di|da)\s+)*[A-ZÀ-Þ][\w'’\-]+"
_ET_AL = r"(?:,?\s+et\s+al\.?)?"
_PARENTHESISED_RE = re.compile(r"\(([^()]{0,250})\)")
_LEAD_IN_RE = re.compile(r"^(?:(?:see also|see|e\.g\.|i\.e\.|cf\.|also|and)[,\s]+)+", re.IGNORECASE)
_PIECE_RE = re.compile(
    rf"^(?P<authors>{_NAME}(?:(?:,\s+(?:(?:and|&)\s+)?|\s+(?:and|&)\s+){_NAME})*{_ET_AL})"
    rf",?\s+(?P<year>{_YEAR})(?:\s*[,:].*)?$"
)
_NARRATIVE_RE = re.compile(
    rf"(?P<authors>{_NAME}(?:\s+(?:and|&)\s+{_NAME})?{_ET_AL})"
    rf"\s+\((?P<year>{_YEAR})(?:[,;:][^()]*)?\)"
)
_NOT_SURNAMES = {
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "figure", "fig", "table",
    "section", "equation", "chapter", "appendix", "in", "see", "since", "during",
    "copyright", "published", "received", "accepted", "volume", "version",
}  # fmt: skip


@dataclass
class CitationReport:
    """Citations found in a manuscript and the problems detected."""

    numeric: Counter[int] = field(default_factory=Counter)
    latex_keys: Counter[str] = field(default_factory=Counter)
    author_year: Counter[tuple[str, str]] = field(default_factory=Counter)
    summary: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    issue_kinds: list[str] = field(default_factory=list)

    def flag(self, kind: str, message: str) -> None:
        """Record an issue. ``kind`` is one of missing, duplicate, uncited,
        numbering, style or incomplete."""
        self.issues.append(message)
        self.issue_kinds.append(kind)

    @property
    def has_citations(self) -> bool:
        """Whether any citation was recognised."""
        return bool(self.numeric or self.latex_keys or self.author_year)

    def messages(self) -> list[str]:
        """Summary lines followed by issues, for reports."""
        if not self.has_citations:
            return ["No citations found."]
        return self.summary + self.issues


def _join_capped(items: list[str], limit: int = 15) -> str:
    """Join items with commas, summarising any beyond ``limit``."""
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" and {len(items) - limit} more"


def _format_numbers(numbers: list[int]) -> str:
    return _join_capped([f"[{number}]" for number in sorted(numbers)])


def _format_author_year(citations: list[tuple[str, str]]) -> str:
    return _join_capped([f"{surname} ({year})" for surname, year in sorted(citations)])


def split_reference_list(text: str) -> tuple[str, str | None]:
    """Split text into the body and the reference list, if one can be located."""
    headings = list(_REFERENCE_HEADING_RE.finditer(text))
    if headings:
        heading = headings[-1]
        return text[: heading.start()], text[heading.end() :]

    # No heading: fall back to the last line starting "[1] " that "[2]" follows.
    for match in reversed(list(_FIRST_BRACKET_ENTRY_RE.finditer(text))):
        if re.search(r"^[ \t]*\[2\]", text[match.end() :], flags=re.MULTILINE):
            return text[: match.start()], text[match.start() :]
    return text, None


def extract_numeric_citations(text: str) -> Counter[int]:
    """Count numeric citations, expanding lists and ranges such as ``[2, 5-7]``."""
    text = _LATEX_OPTIONAL_ARG_RE.sub(" ", text)
    counts: Counter[int] = Counter()
    for match in _NUMERIC_RE.finditer(text):
        numbers: list[int] = []
        for part in re.split(r"[,;]", match.group(1)):
            bounds = [int(value) for value in re.findall(r"\d+", part)]
            if len(bounds) == 1:
                numbers.append(bounds[0])
            elif len(bounds) == 2 and 0 < bounds[1] - bounds[0] <= _MAX_RANGE_SPAN:
                numbers.extend(range(bounds[0], bounds[1] + 1))
            else:
                numbers = []
                break
        # "[0, 1]" is an interval, and a reference is never numbered zero.
        if numbers and all(0 < number <= _MAX_REFERENCE_NUMBER for number in numbers):
            counts.update(numbers)
    return counts


def _first_surname(authors: str) -> str | None:
    match = re.match(_NAME, authors)
    if not match or match.group().lower() in _NOT_SURNAMES:
        return None
    return match.group()


def extract_author_year_citations(text: str) -> Counter[tuple[str, str]]:
    """Count author-year citations as ``(first surname, year)`` pairs."""
    counts: Counter[tuple[str, str]] = Counter()

    for group in _PARENTHESISED_RE.finditer(text):
        for piece in group.group(1).split(";"):
            piece = _LEAD_IN_RE.sub("", " ".join(piece.split()))
            match = _PIECE_RE.match(piece)
            surname = _first_surname(match.group("authors")) if match else None
            if surname:
                counts[(surname, match.group("year"))] += 1

    for match in _NARRATIVE_RE.finditer(text):
        surname = _first_surname(match.group("authors"))
        if surname:
            counts[(surname, match.group("year"))] += 1

    return counts


def reference_list_numbers(references: str) -> list[int]:
    """Entry numbers of a numbered reference list, in order of appearance."""
    bracketed = [int(number) for number in _BRACKET_ENTRY_RE.findall(references)]
    if bracketed:
        return bracketed
    dotted = [int(number) for number in _DOTTED_ENTRY_RE.findall(references)]
    return dotted if 1 in dotted else []


def _in_reference_text(references: str, surname: str, year: str, window: int = 400) -> bool:
    """Whether ``surname`` appears in the references with ``year`` shortly after."""
    for match in re.finditer(rf"\b{re.escape(surname)}\b", references, flags=re.IGNORECASE):
        if year[:4] in references[match.start() : match.start() + window]:
            return True
    return False


def _check_latex(report: CitationReport, source: str, bib_text: str | None) -> None:
    cited = report.latex_keys
    distinct = len(set(cited) - {"*"})
    report.summary.append(
        f"LaTeX citations: {distinct} distinct keys, {sum(cited.values())} occurrences."
    )

    if bib_text and bib_text.strip():
        match = match_bibliography(cited, bib_text)
        report.summary.extend(match.summary())
        for kind, message in match.typed_issues():
            report.flag(kind, message)
        return

    bibitems = extract_bibitem_keys(source)
    if not bibitems:
        resources = extract_bib_resources(source)
        wanted = _join_capped(resources) if resources else "the .bib file"
        report.summary.append(f"Upload {wanted} to check that every cited key exists.")
        return

    report.summary.append(f"Bibliography: {len(set(bibitems))} \\bibitem entries.")
    missing, unused, suggestions = match_keys(cited, bibitems)
    if missing:
        described = [
            f"{key} (did you mean {suggestions[key]}?)" if key in suggestions else key
            for key in missing
        ]
        report.flag("missing", f"Cited but no \\bibitem defines it: {_join_capped(described)}.")
    if unused:
        report.flag("uncited", f"\\bibitem entries never cited: {_join_capped(unused)}.")
    duplicates = [key for key, count in Counter(bibitems).items() if count > 1]
    if duplicates:
        report.flag("duplicate", f"Duplicate \\bibitem keys: {_join_capped(duplicates)}.")


def _check_numeric(report: CitationReport, references: str | None) -> None:
    cited = report.numeric
    report.summary.append(
        f"Numeric citations: {len(cited)} distinct, {sum(cited.values())} occurrences "
        f"(highest [{max(cited)}])."
    )
    if references is None:
        report.summary.append(
            "No reference list was located, so numeric citations were not reconciled."
        )
        return

    listed = reference_list_numbers(references)
    if not listed:
        report.summary.append(
            "The reference list is not numbered, so numeric citations were not reconciled."
        )
        return

    listed_set = set(listed)
    report.summary.append(f"Reference list: {len(listed_set)} numbered entries.")

    missing = [number for number in cited if number not in listed_set]
    if missing:
        report.flag("missing", f"Cited but not in the reference list: {_format_numbers(missing)}.")
    uncited = [number for number in listed_set if number not in cited]
    if uncited:
        report.flag(
            "uncited", f"In the reference list but never cited: {_format_numbers(uncited)}."
        )
    skipped = [number for number in range(1, max(listed_set)) if number not in listed_set]
    if skipped:
        report.flag("numbering", f"Reference list numbering skips: {_format_numbers(skipped)}.")
    repeated = [number for number, count in Counter(listed).items() if count > 1]
    if repeated:
        report.flag("duplicate", f"Reference numbers used twice: {_format_numbers(repeated)}.")


def _check_author_year(
    report: CitationReport, references: str | None, bib_text: str | None
) -> None:
    cited = report.author_year
    report.summary.append(
        f"Author-year citations: {len(cited)} distinct, {sum(cited.values())} occurrences."
    )

    if bib_text and bib_text.strip():
        entries = parse_bibtex(bib_text)
        count = len({entry.key for entry in entries})
        report.summary.append(f"BibTeX file: {count} {'entry' if count == 1 else 'entries'}.")
        unmatched = [pair for pair in cited if not find_entry(entries, *pair)]
        if unmatched:
            report.flag("missing", f"No BibTeX entry matches: {_format_author_year(unmatched)}.")
        return

    if references is None:
        report.summary.append(
            "No reference list was located, so author-year citations were not reconciled."
        )
        return

    unmatched = [pair for pair in cited if not _in_reference_text(references, *pair)]
    if unmatched:
        report.flag(
            "missing", f"No reference-list entry found for: {_format_author_year(unmatched)}."
        )


def analyse_citations(text: str, bib_text: str | None = None) -> CitationReport:
    """Extract citations from manuscript text and reconcile them.

    ``text`` is extracted plain text or raw LaTeX source. ``bib_text`` is the
    optional content of a ``.bib`` file.
    """
    report = CitationReport(latex_keys=extract_cite_keys(text))
    if report.latex_keys:
        _check_latex(report, text, bib_text)
        return report

    body, references = split_reference_list(text)
    report.numeric = extract_numeric_citations(body)
    report.author_year = extract_author_year_citations(body)

    if report.numeric:
        _check_numeric(report, references)
    if report.author_year:
        _check_author_year(report, references, bib_text)
    if len(report.numeric) >= 2 and len(report.author_year) >= 2:
        report.flag(
            "style", "Both numeric and author-year citations appear; check that one style is used."
        )
    return report


def check_citations(text: str, bib_text: str | None = None) -> list[str]:
    """Return citation observations for uploaded text as report lines."""
    return analyse_citations(text, bib_text).messages()
