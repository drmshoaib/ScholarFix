"""Citation extraction and reconciliation against the reference list.

Four citation forms are recognised: numeric (``[1]``, ``[2, 5]``, ``[3–7]``),
superscript numbers (``studies¹,²``, kept as Unicode superscripts by the
parsers), LaTeX (``\\cite`` and its natbib/biblatex variants) and author-year
(``(Smith et al., 2020; Doe 2021a, b)``, ``Smith and Jones (2020)``,
``(Ó Briain 2019)``). Each is reconciled with what the manuscript offers: a
numbered reference list, a ``thebibliography`` block, the reference-list
text, or an uploaded ``.bib`` file.

The checks are heuristics over extracted text. They report what to look at;
they do not certify a bibliography. Each issue carries a confidence: where a
pattern could also be something other than a citation (a superscript could be
a footnote marker, ``Census (2020)`` is not an author), the issue is recorded
with lower confidence and reported less severely.
"""

from __future__ import annotations

import re
import unicodedata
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
# Optional arguments are read up to 500 characters, so an unclosed "[" costs a bounded scan
# rather than one to the end of the text (SEC-1).
_LATEX_OPTIONAL_ARG_RE = re.compile(r"\\(?:\\|[A-Za-z@]++\*?)(?:\s*\[[^\]]{0,500}+\])++")
# "x ∈ [1, 2]", "= [1, 3]" and "the interval [2, 4]" are intervals, not citations.
_INTERVAL_CONTEXT_RE = re.compile(
    r"(?:[=∈≤≥<>×]|\\in|\b(?:interval|intervals|range|ranges|between|within))\s*$",
    flags=re.IGNORECASE,
)

_SUPERSCRIPT_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_SUPERSCRIPT_VALUE = {char: str(index) for index, char in enumerate(_SUPERSCRIPT_DIGITS)}
_SUPERSCRIPT_CITATION_RE = re.compile(
    rf"(?<![\w'’])(?P<word>[^\W\d_{_SUPERSCRIPT_DIGITS}]*[a-zß-ÿ][^\W\d_{_SUPERSCRIPT_DIGITS}]*)"
    r"(?P<punct>[.,;:)\]’'\"”]{0,2})"
    rf"(?P<marks>[{_SUPERSCRIPT_DIGITS}]+(?:\s?[,–⁻\-]\s?[{_SUPERSCRIPT_DIGITS}]+)*)"
    rf"(?![{_SUPERSCRIPT_DIGITS}⁻⁺])"
)

_REFERENCE_HEADING_RE = re.compile(
    r"^[ \t]*(?:§+[ \t]*)?(?:(?:\d+|[IVX]+)\.?[ \t]+)?"
    r"(?:references|reference list|bibliography|works cited|literature cited)"
    r"[ \t]*:?[ \t\r]*$",
    flags=re.IGNORECASE | re.MULTILINE,
)
# Material that often follows the reference list and is not part of it.
_AFTER_REFERENCES_RE = re.compile(
    r"^[ \t]*(?:§+[ \t]*)?(?:"
    r"(?:Appendix|APPENDIX)(?:[ \t]+[A-Z0-9]{1,3}\b)?(?:[ \t]*[.:—\-][^\n]*|[ \t]+[^\n]*)?"
    r"|Appendices|APPENDICES"
    r"|(?:Supplementary|Supporting|SUPPLEMENTARY|SUPPORTING)[ \t]+"
    r"(?:Material|Materials|Information|Data|MATERIAL|INFORMATION|DATA)[^\n]{0,40}"
    r"|(?:Figure|Table)[ \t]+(?:Captions|Legends|captions|legends)"
    r"|Tables|TABLES|Figures|FIGURES|Author [Bb]iographies|Biographies|About the [Aa]uthors?"
    r"|(?:Figure|Fig\.|Table|FIGURE|TABLE)[ \t]+1[.:|][ \t]+[^\n]+"
    r")[ \t\r]*$",
    flags=re.MULTILINE,
)
_FIRST_BRACKET_ENTRY_RE = re.compile(r"^[ \t]*\[1\][ \t]+\S", flags=re.MULTILINE)
_BRACKET_ENTRY_RE = re.compile(r"^[ \t]*\[(\d{1,3})\]", flags=re.MULTILINE)
_DOTTED_ENTRY_RE = re.compile(r"^[ \t]*(\d{1,3})[.)][ \t]+\S", flags=re.MULTILINE)
_NUMBERED_ENTRY_RE = re.compile(r"^[ \t]*(?:\[(\d{1,3})\]|(\d{1,3})[.)])[ \t]+", flags=re.MULTILINE)
_ENTRY_START_RE = re.compile(
    r"^[A-ZÀ-Þ][\w'’\-]+,?\s+(?:[A-Z]\.|[A-Z][a-z]+\b|and\b|&)"
)
_REFERENCE_YEAR_RE = re.compile(r"\b(?:1[6-9]|20)\d{2}\b")

_UPPER = (
    "A-ZÀ-ÖØ-Þ"
    "ĀĂĄĆĈĊČĎĐĒĔĖĘĚĜĞĠĢĤĦĨĪĬĮİĲĴĶĹĻĽĿŁŃŅŇŊŌŎŐŒŔŖŘŚŜŞŠŢŤŦŨŪŬŮŰŲŴŶŸŹŻŽ"
)
_YEAR = r"(?:1[89]|20)\d{2}[a-z]?"
_STATUS = r"(?:n\.\s?d\.|in press|forthcoming)"
_YEAR_OR_STATUS = rf"(?:{_YEAR}|{_STATUS})"
# Later years for the same authors: "2020, 2021", "2020a, b".
_MORE_YEARS = rf"(?:\s*,\s*(?:{_YEAR_OR_STATUS}|[a-z](?=\s*(?:[,;)\]]|$))))*"
_PARTICLE = (
    r"(?:[Vv]an|[Vv]on|[Dd]e|[Dd]el|[Dd]ella|[Dd]er|[Dd]en|[Dd]i|[Dd]a|[Dd]u|[Dd]os|[Dd]as"
    r"|[Ll]a|[Ll]e|[Tt]en|[Tt]er|[Bb]in|[Ii]bn|Ó|Ní|Nic|Mac|St\.?)"
)
_NAME = rf"(?:{_PARTICLE}\s+)*[{_UPPER}][\w'’\-]+"
_ET_AL = r"(?:,?\s+et\s+al\.?)?"
_AUTHORS = rf"{_NAME}(?:(?:,\s+(?:(?:and|&)\s+)?|\s+(?:and|&)\s+){_NAME})*{_ET_AL}"
_PARENTHESISED_RE = re.compile(r"\(([^()]{0,250})\)|\[([^\[\]]{0,250})\]")
_LEAD_IN_RE = re.compile(
    r"^(?:(?:see also|see|e\.g\.|eg\.|i\.e\.|cf\.|also|and|for example|for a review see)"
    r"[,:\s]+)+",
    re.IGNORECASE,
)
_PIECE_RE = re.compile(
    rf"^(?P<authors>{_AUTHORS}),?\s+(?P<years>{_YEAR_OR_STATUS}{_MORE_YEARS})"
    r"(?:\s*[,:].*)?$"
)
_NARRATIVE_RE = re.compile(
    rf"(?<![\w'’\-])(?P<authors>{_NAME}(?:\s+(?:and|&)\s+{_NAME})?{_ET_AL})"
    rf"\s+\((?P<years>{_YEAR_OR_STATUS}{_MORE_YEARS})(?:[,;:][^()]*)?\)"
)
# Words around a narrative citation that show a person is meant ("by Doe (2021)",
# "Doe (2021) showed").
_NARRATIVE_LEAD_RE = re.compile(
    r"\b(?:by|of|from|following|after|see|cf\.|in|and|with|unlike|like|to|as)\s+$",
    flags=re.IGNORECASE,
)
_NARRATIVE_VERB_RE = re.compile(
    r"\s+(?:also\s+|first\s+|later\s+|recently\s+)?(?:showed|shows|show|found|finds|find"
    r"|reported|reports|report|proposed|proposes|argued|argues|suggested|suggests"
    r"|demonstrated|demonstrates|observed|observes|noted|notes|used|uses|developed|develops"
    r"|introduced|introduces|described|describes|derived|derives|estimated|estimates"
    r"|measured|measures|concluded|concludes|presented|presents|studied|studies|examined"
    r"|examines|investigated|investigates|applied|applies|extended|extends|defined|defines"
    r"|discussed|discusses|reviewed|reviews|identified|identifies|claimed|claims|noticed"
    r"|pointed|considered|considers|obtained|obtains|provided|provides|wrote|writes)\b"
)
_NOT_SURNAMES = {
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "spring", "summer", "autumn", "winter",
    "fall", "figure", "fig", "figs", "table", "tables", "section", "sections", "equation",
    "eq", "eqs", "chapter", "appendix", "note", "notes", "box", "panel", "step", "stage",
    "phase", "wave", "round", "level", "grade", "version", "release", "edition", "volume",
    "issue", "in", "see", "since", "during", "until", "before", "after", "from", "by",
    "recently", "previously", "later", "earlier", "however", "today", "finally", "first",
    "copyright", "published", "received", "accepted", "revised", "available", "online",
    "census", "survey", "report", "act", "data", "dataset", "database", "study", "trial",
    "cohort", "model", "program", "programme", "project", "policy", "law", "agreement",
    "protocol", "convention", "directive", "regulation", "strategy", "plan", "framework",
    "guidelines", "standard", "index", "olympics", "cup", "games", "conference",
    "workshop", "symposium", "meeting", "summit", "election", "elections", "war", "crisis",
    "pandemic", "earthquake", "hurricane", "storm", "flood", "era", "period", "century",
    "decade", "year", "years", "university", "institute", "centre", "center", "school",
    "college", "hospital", "department", "ministry", "government", "parliament",
    "congress", "senate", "court", "council", "committee", "commission", "office",
    "agency", "company", "inc", "ltd", "corporation", "group", "team", "class", "the",
    "this", "that", "these", "those", "our", "their", "its", "his", "her", "we", "it",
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
    issue_confidence: list[str] = field(default_factory=list)
    numeric_from_superscripts: bool = False

    def flag(self, kind: str, message: str, confidence: str = "high") -> None:
        """Record an issue. ``kind`` is one of missing, duplicate, uncited,
        numbering, style or incomplete; ``confidence`` is high, medium or low."""
        self.issues.append(message)
        self.issue_kinds.append(kind)
        self.issue_confidence.append(confidence)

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


def fold(text: str) -> str:
    """Lower-case text with accents removed, for matching names (Müller = Muller)."""
    text = unicodedata.normalize("NFKD", text.replace("ß", "ss").replace("ø", "o"))
    text = text.replace("Ø", "O").replace("ł", "l").replace("Ł", "L").replace("đ", "d")
    return "".join(char for char in text if not unicodedata.combining(char)).lower()


# ---------------------------------------------------------------------------
# Locating the reference list
# ---------------------------------------------------------------------------


def split_back_matter(text: str) -> tuple[str, str | None, str]:
    """Split text into what precedes the reference list, the list, and what follows it.

    What follows is appendices, supplementary material and figure legends
    placed after the references; it is empty when there are none. Without a
    recognisable reference list the result is ``(text, None, "")``.
    """
    headings = list(_REFERENCE_HEADING_RE.finditer(text))
    if headings:
        heading = headings[-1]
        before, after = text[: heading.start()], text[heading.end() :]
    else:
        # No heading: fall back to the last line starting "[1] " that "[2]" follows.
        for match in reversed(list(_FIRST_BRACKET_ENTRY_RE.finditer(text))):
            if re.search(r"^[ \t]*\[2\]", text[match.end() :], flags=re.MULTILINE):
                before, after = text[: match.start()], text[match.start() :]
                break
        else:
            return text, None, ""

    end = _AFTER_REFERENCES_RE.search(after)
    if end and after[: end.start()].strip():
        return before, after[: end.start()], after[end.start() :]
    return before, after, ""


def split_reference_list(text: str) -> tuple[str, str | None]:
    """Split text into the body and the reference list, if one can be located.

    Appendices, supplementary material and figure legends that follow the
    reference list are returned with the body, not the references.
    """
    before, references, tail = split_back_matter(text)
    if tail:
        return before.rstrip() + "\n\n" + tail, references
    return before, references


def reference_entries(reference_list: str) -> list[tuple[str, str]]:
    """Entries of a reference list as ``(label, text)`` pairs.

    Numbered lists are split at their numbers. Unnumbered lists are split at
    blank lines, or failing that at lines that look like the start of an entry.
    """
    markers = list(_NUMBERED_ENTRY_RE.finditer(reference_list))
    starts_numbered = bool(markers) and not reference_list[: markers[0].start()].strip()
    if len(markers) >= 2 or starts_numbered:
        entries = []
        for index, marker in enumerate(markers):
            end = markers[index + 1].start() if index + 1 < len(markers) else len(reference_list)
            number = marker.group(1) or marker.group(2)
            entries.append((f"[{number}]", reference_list[marker.end() : end]))
        return entries

    blocks = [block for block in re.split(r"\n[ \t]*\n", reference_list) if block.strip()]
    if len(blocks) < 2:
        blocks, current = [], ""
        for line in reference_list.splitlines():
            line = line.strip()
            if current and _ENTRY_START_RE.match(line) and _REFERENCE_YEAR_RE.search(current):
                blocks.append(current)
                current = line
            else:
                current = f"{current} {line}".strip()
        if current:
            blocks.append(current)
    return [(f"Reference {number}", block) for number, block in enumerate(blocks, start=1)]


def reference_list_numbers(references: str) -> list[int]:
    """Entry numbers of a numbered reference list, in order of appearance."""
    bracketed = [int(number) for number in _BRACKET_ENTRY_RE.findall(references)]
    if bracketed:
        return bracketed
    dotted = [int(number) for number in _DOTTED_ENTRY_RE.findall(references)]
    return dotted if 1 in dotted else []


# ---------------------------------------------------------------------------
# Extracting citations
# ---------------------------------------------------------------------------


def _expand(parts: list[str]) -> list[int]:
    """Numbers from ``["2", "5-7"]``; an empty list if any part is not a citation."""
    numbers: list[int] = []
    for part in parts:
        bounds = [int(value) for value in re.findall(r"\d+", part)]
        if len(bounds) == 1:
            numbers.append(bounds[0])
        elif len(bounds) == 2 and 0 < bounds[1] - bounds[0] <= _MAX_RANGE_SPAN:
            numbers.extend(range(bounds[0], bounds[1] + 1))
        else:
            return []
    # "[0, 1]" is an interval, and a reference is never numbered zero.
    if numbers and all(0 < number <= _MAX_REFERENCE_NUMBER for number in numbers):
        return numbers
    return []


def extract_numeric_citations(text: str) -> Counter[int]:
    """Count numeric citations, expanding lists and ranges such as ``[2, 5-7]``."""
    text = _LATEX_OPTIONAL_ARG_RE.sub(" ", text)
    counts: Counter[int] = Counter()
    for match in _NUMERIC_RE.finditer(text):
        if _INTERVAL_CONTEXT_RE.search(text[max(match.start() - 20, 0) : match.start()]):
            continue
        counts.update(_expand(re.split(r"[,;]", match.group(1))))
    return counts


def extract_superscript_citations(text: str) -> Counter[int]:
    """Count superscript numbers that follow a word, such as ``studies¹,²`` or ``work³⁻⁵``.

    Exponents are excluded: a superscript after a digit (``10⁻³``), after a
    short unit or symbol (``m²``, ``R²``), or starting with a sign (``s⁻¹``).
    """
    counts: Counter[int] = Counter()
    for match in _SUPERSCRIPT_CITATION_RE.finditer(text):
        if len(match.group("word")) < 3:
            continue
        marks = "".join(_SUPERSCRIPT_VALUE.get(char, char) for char in match.group("marks"))
        counts.update(_expand(re.split(r",", marks.replace("⁻", "-"))))
    return counts


def _surname(authors: str) -> str | None:
    match = re.match(_NAME, authors)
    if not match:
        return None
    name = re.sub(r"['’]s$", "", match.group())
    last = name.split()[-1]
    if (
        fold(last) in _NOT_SURNAMES
        or fold(name) in _NOT_SURNAMES
        or any(char.isdigit() for char in name)
        or not last[0].isupper()
    ):
        return None
    return name


def _years(text: str) -> list[str]:
    """Years from "2020a, b, 2021" as ``["2020a", "2020b", "2021"]``."""
    years: list[str] = []
    for part in re.split(r"\s*,\s*", text.strip()):
        if re.fullmatch(r"[a-z]", part) and years and re.match(r"\d{4}", years[-1]):
            years.append(years[-1][:4] + part)
        elif part:
            years.append(" ".join(part.split()))
    return years


def _author_year_evidence(text: str) -> tuple[Counter[tuple[str, str]], set[tuple[str, str]]]:
    """Author-year citations, and those whose form leaves no doubt they are citations.

    A parenthetical citation, one with "et al." or two authors, or one that
    recurs, is clear. A single capitalised word before a year in brackets
    ("Census (2020)") may be something else.
    """
    counts: Counter[tuple[str, str]] = Counter()
    clear: set[tuple[str, str]] = set()

    for group in _PARENTHESISED_RE.finditer(text):
        content = group.group(1) if group.group(1) is not None else group.group(2)
        for piece in content.split(";"):
            piece = _LEAD_IN_RE.sub("", " ".join(piece.split()))
            match = _PIECE_RE.match(piece)
            surname = _surname(match.group("authors")) if match else None
            if not surname:
                continue
            for year in _years(match.group("years")):
                counts[(surname, year)] += 1
                if not surname.isupper():
                    clear.add((surname, year))

    for match in _NARRATIVE_RE.finditer(text):
        surname = _surname(match.group("authors"))
        if not surname:
            continue
        several = bool(re.search(r"\bet\s+al\b|\s(?:and|&)\s", match.group("authors")))
        cued = bool(
            _NARRATIVE_LEAD_RE.search(text[max(match.start() - 25, 0) : match.start()])
            or _NARRATIVE_VERB_RE.match(text, match.end())
            or re.search(r"['’]s$", match.group("authors"))
        )
        for year in _years(match.group("years")):
            counts[(surname, year)] += 1
            if (several or cued) and not surname.isupper():
                clear.add((surname, year))

    clear.update(key for key, count in counts.items() if count >= 2 and not key[0].isupper())
    return counts, clear


def extract_author_year_citations(text: str) -> Counter[tuple[str, str]]:
    """Count author-year citations as ``(first surname, year)`` pairs."""
    return _author_year_evidence(text)[0]


# ---------------------------------------------------------------------------
# Reconciling
# ---------------------------------------------------------------------------


def _name_pattern(surname: str) -> re.Pattern:
    return re.compile(rf"(?<!\w){re.escape(fold(surname))}(?!\w)")


def _year_present(text: str, year: str) -> bool:
    if re.match(r"\d{4}", year):
        return year[:4] in text
    status = fold(year)
    return ("n.d" in text or "n. d" in text) if status.startswith("n.") else status in text


def _in_reference_text(
    references: str, surname: str, year: str, entries: list[str] | None = None, window: int = 400
) -> bool:
    """Whether ``surname`` appears in the references with ``year`` near it.

    The name is matched without accents or case, and a name with a particle
    ("van Dijk") also matches its last word, because styles that invert
    particles list it as "Dijk, A. van".
    """
    folded = fold(references)
    names = [surname]
    if " " in surname:
        names.append(surname.split()[-1])
    for name in names:
        pattern = _name_pattern(name)
        for entry in entries or []:
            if pattern.search(entry) and _year_present(entry, year):
                return True
        for match in pattern.finditer(folded):
            if _year_present(folded[match.start() : match.start() + window], year):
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
    form = "Superscript citations" if report.numeric_from_superscripts else "Numeric citations"
    report.summary.append(
        f"{form}: {len(cited)} distinct, {sum(cited.values())} occurrences "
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

    # Superscripts can also be footnote markers, and some may not survive extraction.
    superscript = report.numeric_from_superscripts
    missing = [number for number in cited if number not in listed_set]
    if missing:
        report.flag(
            "missing",
            f"Cited but not in the reference list: {_format_numbers(missing)}.",
            "medium" if superscript else "high",
        )
    uncited = [number for number in listed_set if number not in cited]
    if uncited:
        report.flag(
            "uncited",
            f"In the reference list but never cited: {_format_numbers(uncited)}.",
            "low" if superscript else "high",
        )
    skipped = [number for number in range(1, max(listed_set)) if number not in listed_set]
    if skipped:
        report.flag("numbering", f"Reference list numbering skips: {_format_numbers(skipped)}.")
    repeated = [number for number, count in Counter(listed).items() if count > 1]
    if repeated:
        report.flag("duplicate", f"Reference numbers used twice: {_format_numbers(repeated)}.")


def _check_author_year(
    report: CitationReport,
    references: str | None,
    bib_text: str | None,
    clear: set[tuple[str, str]],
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
        _flag_unmatched(report, unmatched, clear, "No BibTeX entry matches")
        return

    if references is None:
        report.summary.append(
            "No reference list was located, so author-year citations were not reconciled."
        )
        return

    parsed = reference_entries(references)
    entries = [fold(text) for _label, text in parsed]
    unmatched = [pair for pair in cited if not _in_reference_text(references, *pair, entries)]
    _flag_unmatched(report, unmatched, clear, "No reference-list entry found for")
    # With no citation that is clearly a citation, an unmatched entry says little.
    if clear and not (report.numeric and reference_list_numbers(references)):
        _check_uncited_author_year(report, parsed)


_ENTRY_YEAR_RE = re.compile(r"(?<![\w])((?:1[6-9]|20)\d{2})([a-z])?(?![\w])")
_ENTRY_STATUS_RE = re.compile(r"\b(n\.\s?d\.|in press|forthcoming)", re.IGNORECASE)
_PERSON_START_RE = re.compile(
    rf"^\s*(?:[{_UPPER}][\w'’\-]+,\s+[{_UPPER}]"  # Smith, J.
    rf"|(?:[{_UPPER}]\.\s*-?)+\s*(?:{_PARTICLE}\s+)*[{_UPPER}][\w'’\-]{{2,}}"  # J. Smith
    rf"|(?:{_PARTICLE}\s+)*[{_UPPER}][\w'’\-]+\s+[{_UPPER}]{{1,3}}[\s,.])"  # Smith JK
)
_LEADING_INITIALS_RE = re.compile(rf"^(?:[{_UPPER}]\.\s*-?)+\s*")


def _entry_label(text: str) -> str:
    """First-author surname of a reference entry, or its first few words."""
    text = " ".join(text.split())
    if not _PERSON_START_RE.match(text):
        return " ".join(re.split(r"[.(,]", text, maxsplit=1)[0].split()[:6]) or text[:30]
    match = re.match(rf"(?:{_NAME})(?=\s*,|\s+[{_UPPER}]{{1,3}}[\s,.]|\s*\()", text)
    if match:
        return match.group()
    stripped = _LEADING_INITIALS_RE.sub("", text)
    match = re.match(_NAME, stripped)
    if match:
        return match.group()
    return " ".join(re.split(r"[.(,]", text, maxsplit=1)[0].split()[:4]) or text[:30]


def _surname_forms(surname: str) -> list[str]:
    forms = [fold(surname)]
    if " " in surname:
        forms.append(fold(surname.split()[-1]))
    return forms


def _entry_years(text: str) -> tuple[list[tuple[str, str]], int]:
    """Years in a reference entry as ``(year, suffix)`` pairs, and the first one's offset."""
    found = [(m.group(1), m.group(2) or "") for m in _ENTRY_YEAR_RE.finditer(text)]
    first = _ENTRY_YEAR_RE.search(text)
    for status in _ENTRY_STATUS_RE.finditer(text):
        found.append((fold(" ".join(status.group(1).split())), ""))
    return found, (first.start() if first else len(text))


def _year_matches(cited: str, entry_year: str, entry_suffix: str) -> bool:
    if re.match(r"\d{4}", cited):
        suffix = cited[4:]
        same_suffix = not suffix or not entry_suffix or suffix == entry_suffix
        return cited[:4] == entry_year and same_suffix
    return fold(" ".join(cited.split())).replace(". ", ".") == entry_year


def _check_uncited_author_year(report: CitationReport, entries: list[tuple[str, str]]) -> None:
    """Report reference entries whose first author and year match no citation.

    An entry counts as cited when a cited surname appears among its authors
    (before the year, so "Smith, J., & Jones, K. (2020)" and "J. Smith and
    K. Jones, 2020" are both read) and a cited year agrees, ignoring accents
    and case. The test is deliberately generous: it prefers to miss an
    uncited entry than to flag one that is cited.
    """
    cited = [(_surname_forms(name), year) for name, year in report.author_year]
    judged = 0
    unmatched: list[tuple[str, str, str]] = []  # label, year, confidence
    for _label, text in entries:
        text = " ".join(text.split())
        years, first_year = _entry_years(text)
        if len(text) < 20 or not years:
            continue
        judged += 1
        region_raw = text[:first_year] if first_year >= 3 else text[:150]
        region_raw = region_raw[:300]
        region = fold(region_raw)

        def present(forms: list[str], region: str = region) -> bool:
            return any(_name_pattern(form).search(region) for form in forms)

        named = [(forms, year) for forms, year in cited if present(forms)]
        if any(
            _year_matches(year, entry_year, suffix)
            for _forms, year in named
            for entry_year, suffix in years
        ):
            continue

        confidence = "high"
        if (
            any(suffix for _y, suffix in years)
            or any(len(year) > 4 and year[:4].isdigit() for _f, year in named)
            or named
            or not region_raw.isascii()
            or re.search(r"\bet\s+al\b", region_raw, flags=re.IGNORECASE)
        ):
            confidence = "medium"
        if not _PERSON_START_RE.match(text):
            confidence = "low"
        label = _entry_label(text)
        shown = next((f"{y}{s}" for y, s in years if y.isdigit()), years[0][0])
        unmatched.append((label, shown, confidence))

    report.summary.append(f"Reference list: {judged} entries with a year.")
    if not unmatched:
        return
    matched = judged - len(unmatched)
    if judged >= 5 and matched * 4 < judged:
        # Few entries match at all: the citations or the list were probably
        # not read correctly, so nothing here is reliable.
        unmatched = [(label, year, "low") for label, year, _c in unmatched]

    for confidence in ("high", "medium", "low"):
        group = sorted({(label, year) for label, year, c in unmatched if c == confidence})
        if not group:
            continue
        lead = "In the reference list but possibly never cited"
        if confidence != "high":
            lead += " (matching was uncertain)"
        report.flag("uncited", f"{lead}: {_format_author_year(group)}.", confidence)


def _flag_unmatched(
    report: CitationReport,
    unmatched: list[tuple[str, str]],
    clear: set[tuple[str, str]],
    lead: str,
) -> None:
    certain = [pair for pair in unmatched if pair in clear]
    possible = [pair for pair in unmatched if pair not in clear]
    if certain:
        report.flag("missing", f"{lead}: {_format_author_year(certain)}.")
    if possible:
        report.flag(
            "missing",
            f"{lead} (these may not be citations): {_format_author_year(possible)}.",
            "medium",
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
    report.author_year, clear = _author_year_evidence(body)

    # Superscript numbers count as citations only for a numbered reference list.
    if len(report.numeric) < 2 and references and reference_list_numbers(references):
        superscripts = extract_superscript_citations(body)
        if len(superscripts) >= 2:
            report.numeric = superscripts
            report.numeric_from_superscripts = True

    if report.numeric:
        _check_numeric(report, references)
    if report.author_year:
        _check_author_year(report, references, bib_text, clear)
    if len(report.numeric) >= 3 and len(report.author_year) >= 3:
        report.flag(
            "style",
            "Both numeric and author-year citations appear; check that one style is used.",
            "medium",
        )
    return report


def check_citations(text: str, bib_text: str | None = None) -> list[str]:
    """Return citation observations for uploaded text as report lines."""
    return analyse_citations(text, bib_text).messages()
