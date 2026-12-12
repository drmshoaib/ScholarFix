"""Check a manuscript against a journal's submission requirements.

The requirements are numbers and section names the author enters from the
journal's author guidelines: word limits, a cap on references, sections that
must be present and the citation style. The shipped profiles are starting
points, not the rules of any particular journal.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from bibtex.bib_matcher import extract_bibitem_keys
from feedback.citation_checker import (
    CitationReport,
    reference_list_numbers,
    split_back_matter,
    split_reference_list,
)
from feedback.findings import Finding
from utils.sections import extract_section, latex_sections

CITATION_STYLES = ("Either", "Numeric", "Author-year")

# Section name -> pattern for its heading. Statements may also appear as run-in text.
SECTION_PATTERNS = {
    "Abstract": r"abstract|summary",
    "Keywords": r"key\s?words",
    "Introduction": r"introduction|background",
    "Methods": (
        r"methods?|methodology|materials and methods|methods and materials"
        r"|(?:data|model|theory|study area|patients|participants)(?:,? and | & )methods?"
        r"|experimental(?: section| design| procedures?| details| setup)?"
    ),
    "Results": r"results(?: and (?:discussion|analysis))?|findings",
    "Discussion": r"(?:results and )?discussion(?: and conclusions?)?",
    "Conclusion": (
        r"conclusions?(?: and (?:outlook|future work|perspectives|recommendations))?"
        r"|(?:summary|discussion) and conclusions?|concluding remarks|final remarks"
    ),
    "Acknowledgements": r"acknowledge?ments?",
    "References": r"references|bibliography|works cited|literature cited|reference list",
    "Data availability statement": (
        r"(?:code and )?data(?: and (?:code|software|materials))? availability(?: statement)?"
        r"|availability of (?:data|data and materials)|data accessibility(?: statement)?"
        r"|data sharing(?: statement)?|open research(?: statement)?"
    ),
    "Conflict of interest statement": (
        r"conflicts? of interests?(?: statement)?|competing (?:financial )?interests?"
        r"|declarations? of (?:competing )?interests?|disclosure statement"
    ),
    "Funding statement": (
        r"funding(?: (?:information|sources?|statement))?|sources? of funding|financial support"
    ),
}
_STATEMENTS = {"Data availability statement", "Conflict of interest statement"}
# Funding is often stated in the acknowledgements rather than under its own heading.
_FUNDING_PROSE_RE = re.compile(
    r"\b(?:funded by|funding (?:from|by|was provided)|financial(?:ly)? support(?:ed)?|"
    r"supported by (?:a |the )?(?:grant|award|fellowship))",
    flags=re.IGNORECASE,
)
_HEADING_PREFIX = r"^[ \t]*(?:§+[ \t]*)?(?:(?:\d+(?:\.\d+)*|[IVX]+)\.?[ \t]*\|?[ \t]+)?"
# A word is what a word processor counts: a run of characters between spaces that has a
# letter or a digit in it. Punctuation on its own (an en dash, "=") is not a word.
_HAS_WORD_CHARACTER_RE = re.compile(r"[^\W_]")
# Over a limit by no more than this share is reported as "slightly over".
NEAR_LIMIT_SHARE = 0.05
# Optional arguments are read up to 500 characters: an unclosed "[" must not cost a scan to
# the end of the text for every command (SEC-1).
_LATEX_MARKUP_RE = re.compile(r"\$[^$]*\$|(?<!\\)%.*|\\[A-Za-z@]++\*?(?:\[[^\]]{0,500}+\])*+")


@dataclass(frozen=True)
class JournalRequirements:
    """Submission requirements. A limit of zero means "no limit"."""

    name: str = "Custom"
    abstract_words: int = 0
    main_text_words: int = 0
    max_references: int = 0
    required_sections: tuple[str, ...] = ()
    citation_style: str = "Either"

    def to_dict(self) -> dict:
        """Plain-dictionary form, for session storage."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> JournalRequirements:
        """Build from a dictionary, ignoring unknown keys and bad values."""
        style = data.get("citation_style", "Either")
        return cls(
            name=str(data.get("name", "Custom")),
            abstract_words=max(int(data.get("abstract_words", 0) or 0), 0),
            main_text_words=max(int(data.get("main_text_words", 0) or 0), 0),
            max_references=max(int(data.get("max_references", 0) or 0), 0),
            required_sections=tuple(
                name for name in data.get("required_sections", ()) if name in SECTION_PATTERNS
            ),
            citation_style=style if style in CITATION_STYLES else "Either",
        )


@dataclass
class ManuscriptFacts:
    """What was measured in the manuscript. ``None`` means it could not be determined."""

    abstract_words: int | None
    main_text_words: int
    reference_count: int | None
    sections_present: set[str] = field(default_factory=set)
    numeric_citations: int = 0
    author_year_citations: int = 0
    is_latex: bool = False


def load_profiles(path: Path) -> dict[str, JournalRequirements]:
    """Load named requirement profiles from a JSON file; an unreadable file gives none."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {
        name: JournalRequirements.from_dict({**values, "name": name})
        for name, values in raw.items()
        if isinstance(values, dict)
    }


def _count_words(text: str) -> int:
    return sum(1 for token in text.split() if _HAS_WORD_CHARACTER_RE.search(token))


def sections_present(text: str, source: str = "") -> set[str]:
    """Names from ``SECTION_PATTERNS`` found in the manuscript.

    ``text`` is the extracted plain text. ``source`` is the LaTeX source when
    there is one, which is consulted for the abstract environment and bibliography.
    """
    found = set()
    for name, pattern in SECTION_PATTERNS.items():
        heading = re.compile(
            rf"{_HEADING_PREFIX}(?:{pattern})\b[ \t]*(?:[.:\u2014\-].*)?$",
            flags=re.IGNORECASE | re.MULTILINE,
        )
        if heading.search(text):
            found.add(name)
        elif name in _STATEMENTS and re.search(rf"\b(?:{pattern})\b", text, flags=re.IGNORECASE):
            found.add(name)
        elif name == "Funding statement" and _FUNDING_PROSE_RE.search(text):
            found.add(name)
    if "\\begin{abstract}" in source:
        found.add("Abstract")
    if re.search(r"\\begin\{thebibliography\}|\\bibliography\s*\{|\\printbibliography", source):
        found.add("References")
    return found


def manuscript_facts(
    text: str,
    citation_report: CitationReport,
    source: str = "",
) -> ManuscriptFacts:
    """Measure the manuscript. ``source`` is the LaTeX source for a ``.tex`` upload.

    The main-text count excludes the abstract, the reference list and anything
    after it (appendices, figure legends, supplementary material), as most
    journals do.
    """
    is_latex = bool(source)
    body, reference_list = split_reference_list(text)
    before_references, _list, _tail = split_back_matter(text)

    abstract, found = extract_section(body, "abstract", max_chars=50_000)
    abstract_words: int | None = _count_words(abstract) if found else None
    if abstract_words is None and is_latex:
        latex_abstract = dict(latex_sections(source)).get("Abstract")
        if latex_abstract:
            abstract_words = _count_words(_LATEX_MARKUP_RE.sub(" ", latex_abstract))

    if is_latex:
        bibitems = extract_bibitem_keys(source)
        cited = set(citation_report.latex_keys) - {"*"}
        reference_count = len(set(bibitems)) if bibitems else (len(cited) or None)
        # The plain text of a LaTeX file still contains its bibliography entries.
        if bibitems and reference_list is None:
            match = re.search(r"\\begin\{thebibliography\}.*", source, flags=re.DOTALL)
            bibliography_words = (
                _count_words(_LATEX_MARKUP_RE.sub(" ", match.group())) if match else 0
            )
        else:
            bibliography_words = 0
    else:
        numbers = set(reference_list_numbers(reference_list)) if reference_list else set()
        reference_count = len(numbers) or None
        bibliography_words = 0

    main_words = max(
        _count_words(before_references) - (abstract_words or 0) - bibliography_words, 0
    )
    return ManuscriptFacts(
        abstract_words=abstract_words,
        main_text_words=main_words,
        reference_count=reference_count,
        sections_present=sections_present(text, source),
        numeric_citations=len(citation_report.numeric),
        author_year_citations=len(citation_report.author_year),
        is_latex=is_latex,
    )


def _over_limit(
    label: str, value: int, limit: int, unit: str, action: str, approximate: bool = False
) -> Finding:
    """A limit exceeded. An approximate count only slightly over the limit is medium."""
    near = approximate and value - limit <= max(NEAR_LIMIT_SHARE * limit, 1)
    detail = f"That is {value - limit:,} over."
    if near:
        detail += (
            " Word counts differ a little between tools, so check the count in your editor "
            "before cutting."
        )
    return Finding(
        severity="medium" if near else "high",
        category="Journal requirements",
        title=f"{label}: {value:,} {unit}, and the limit is {limit:,}",
        detail=detail,
        suggestion=action,
        confidence="medium" if near else "high",
    )


def journal_findings(
    requirements: JournalRequirements, facts: ManuscriptFacts
) -> tuple[list[str], list[Finding]]:
    """Summary lines and findings for a manuscript measured against requirements."""
    findings: list[Finding] = []
    measured: list[str] = []

    if requirements.abstract_words:
        if facts.abstract_words is None:
            measured.append("abstract not found, so its length was not checked")
        else:
            measured.append(
                f"abstract {facts.abstract_words:,} of {requirements.abstract_words:,} words"
            )
            if facts.abstract_words > requirements.abstract_words:
                findings.append(
                    _over_limit(
                        "Abstract",
                        facts.abstract_words,
                        requirements.abstract_words,
                        "words",
                        "Shorten the abstract to fit.",
                        approximate=True,
                    )
                )

    if requirements.main_text_words:
        measured.append(
            f"main text about {facts.main_text_words:,} of {requirements.main_text_words:,} words"
        )
        if facts.main_text_words > requirements.main_text_words:
            findings.append(
                _over_limit(
                    "Main text",
                    facts.main_text_words,
                    requirements.main_text_words,
                    "words",
                    "Cut the text to fit. The count excludes the abstract, the reference "
                    "list and anything after it, and is approximate for PDF uploads.",
                    approximate=True,
                )
            )

    if requirements.max_references:
        if facts.reference_count is None:
            measured.append("references could not be counted")
        else:
            measured.append(f"{facts.reference_count} of {requirements.max_references} references")
            if facts.reference_count > requirements.max_references:
                findings.append(
                    _over_limit(
                        "References",
                        facts.reference_count,
                        requirements.max_references,
                        "entries",
                        "Remove the least essential references.",
                    )
                )

    missing = [
        name for name in requirements.required_sections if name not in facts.sections_present
    ]
    if requirements.required_sections:
        present = len(requirements.required_sections) - len(missing)
        measured.append(f"{present} of {len(requirements.required_sections)} required sections")
    if missing:
        findings.append(
            Finding(
                severity="high",
                category="Journal requirements",
                title=f"Required {'section' if len(missing) == 1 else 'sections'} not found: "
                + ", ".join(missing),
                detail="No heading with this name, or a common variant of it, was found.",
                suggestion="Add what is missing. If it is present under another heading, "
                "check that the journal accepts that wording.",
            )
        )

    style = requirements.citation_style
    if style != "Either" and not facts.is_latex:
        uses_numeric = facts.numeric_citations >= 2
        uses_author_year = facts.author_year_citations >= 2
        wrong = (style == "Numeric" and uses_author_year and not uses_numeric) or (
            style == "Author-year" and uses_numeric and not uses_author_year
        )
        if wrong:
            other = "author-year" if style == "Numeric" else "numeric"
            findings.append(
                Finding(
                    severity="medium",
                    category="Journal requirements",
                    title=f"Citations are {other}, and the journal asks for {style.lower()}",
                    suggestion="Convert the citations and the reference list to the "
                    "journal's style.",
                )
            )

    if not measured:
        return [], findings
    verdict = "all met" if not findings else f"{len(findings)} not met"
    return [f"{requirements.name} requirements ({verdict}): {'; '.join(measured)}."], findings
