"""Turn the individual checks into one prioritised list of findings.

A finding is what the author reads: a severity, a plain title, the evidence
(quoted sentences where the check has them) and a suggested action.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from feedback.citation_checker import CitationReport, split_reference_list
from utils.sections import extract_section, section_at
from utils.text_metrics import split_sentences

SEVERITIES = ("high", "medium", "low")
SEVERITY_LABELS = {
    "high": "Fix before submitting",
    "medium": "Worth checking",
    "low": "Suggestions",
}

LONG_SENTENCE_WORDS = 40
VERY_LONG_SENTENCE_WORDS = 60
ABSTRACT_WORD_LIMIT = 300
_MAX_QUOTES = 3
_MAX_QUOTE_CHARS = 420

_CITATION_FINDINGS = {
    "missing": (
        "high",
        "Citations with no matching reference",
        "Add the missing references, or correct the citation if it is a typo.",
    ),
    "duplicate": (
        "high",
        "Duplicate references",
        "Keep one entry for each source and update the citations that point to the other.",
    ),
    "uncited": (
        "medium",
        "References that are never cited",
        "Cite them in the text or remove them; most journals require every reference to be cited.",
    ),
    "numbering": (
        "medium",
        "Gaps in the reference numbering",
        "Renumber the reference list so that it runs without gaps.",
    ),
    "style": (
        "medium",
        "Mixed citation styles",
        "Use the one citation style your target journal asks for.",
    ),
    "incomplete": (
        "low",
        "References with missing details",
        "Complete these entries so the reference list prints in full.",
    ),
}

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'’\-]*")
_REPEATED_WORD_RE = re.compile(r"\b([A-Za-z]{2,})\s+\1\b", flags=re.IGNORECASE)
_ALLOWED_REPEATS = {"that", "had", "is", "very", "so", "bye", "no"}
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,5}s?\b")
_COMMON_ACRONYMS = {
    "USA", "UK", "EU", "UN", "US", "PDF", "DNA", "RNA", "DOI", "ISBN", "ISSN", "URL", "HTTP",
    "HTTPS", "PHD", "MSC", "BSC", "II", "III", "IV", "VI", "VII", "VIII", "IX", "XI", "XII",
    "OK", "AM", "PM", "AD", "BC", "CEO", "IEEE", "ACM", "NASA", "MIT", "ID", "TV", "AI",
}  # fmt: skip


@dataclass(frozen=True)
class Quote:
    """A passage from the manuscript that supports a finding."""

    text: str
    location: str = ""


@dataclass(frozen=True)
class Finding:
    """One item of feedback for the author."""

    severity: str
    category: str
    title: str
    detail: str = ""
    quotes: tuple[Quote, ...] = ()
    suggestion: str = ""


def _shorten(text: str, limit: int = _MAX_QUOTE_CHARS) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _location(text: str, passage: str) -> str:
    """Section name for a passage, found by its opening words."""
    words = passage.split()[:6]
    match = re.search(r"\s+".join(re.escape(word) for word in words), text) if words else None
    section = section_at(text, match.start()) if match else None
    return section or ""


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else plural or singular + 's'}"


def citation_findings(report: CitationReport) -> list[Finding]:
    """Findings for each citation issue in the report."""
    findings = []
    for kind, message in zip(report.issue_kinds, report.issues, strict=True):
        severity, title, suggestion = _CITATION_FINDINGS[kind]
        findings.append(
            Finding(
                severity=severity,
                category="Citations",
                title=title,
                detail=message,
                suggestion=suggestion,
            )
        )
    return findings


def long_sentence_finding(body: str) -> Finding | None:
    """Flag sentences long enough that a reader is likely to lose the thread."""
    long_sentences = []
    for sentence in split_sentences(body):
        tokens = sentence.split()
        words = _WORD_RE.findall(sentence)
        # Tables and equations extracted from a PDF look like long "sentences" of symbols.
        if len(words) > LONG_SENTENCE_WORDS and len(words) >= 0.7 * len(tokens):
            long_sentences.append((len(words), sentence))
    if not long_sentences:
        return None

    long_sentences.sort(key=lambda item: -item[0])
    longest = long_sentences[0][0]
    serious = len(long_sentences) >= 3 or longest > VERY_LONG_SENTENCE_WORDS
    quotes = tuple(
        Quote(
            text=_shorten(sentence),
            location=" · ".join(
                part for part in (_location(body, sentence), f"{count} words") if part
            ),
        )
        for count, sentence in long_sentences[:_MAX_QUOTES]
    )
    return Finding(
        severity="medium" if serious else "low",
        category="Clarity",
        title=f"{_plural(len(long_sentences), 'sentence')} longer than {LONG_SENTENCE_WORDS} words",
        detail=(
            f"The longest has {longest} words."
            if len(long_sentences) <= _MAX_QUOTES
            else f"The longest has {longest} words. The {_MAX_QUOTES} longest are shown."
        ),
        quotes=quotes,
        suggestion="Split each into two or three sentences, with one idea in each.",
    )


def repeated_word_finding(body: str) -> Finding | None:
    """Flag accidental repetitions such as "the the"."""
    quotes = []
    for match in _REPEATED_WORD_RE.finditer(body):
        if match.group(1).lower() in _ALLOWED_REPEATS:
            continue
        start, end = max(match.start() - 45, 0), min(match.end() + 45, len(body))
        snippet = " ".join(body[start:end].split())
        quotes.append(Quote(text=f"…{snippet}…", location=_location(body, match.group())))
    if not quotes:
        return None
    return Finding(
        severity="medium",
        category="Clarity",
        title=f"{_plural(len(quotes), 'repeated word')}",
        detail="The same word appears twice in a row.",
        quotes=tuple(quotes[:_MAX_QUOTES]),
        suggestion="Delete the repeated word.",
    )


def acronym_finding(body: str) -> Finding | None:
    """Flag acronyms used repeatedly but never introduced in brackets."""
    counts: Counter[str] = Counter()
    for line in body.splitlines():
        letters = [char for char in line if char.isalpha()]
        if letters and all(char.isupper() for char in letters):
            continue  # an upper-case heading, not an acronym
        counts.update(match.group().rstrip("s") for match in _ACRONYM_RE.finditer(line))

    undefined = [
        acronym
        for acronym, count in counts.items()
        if count >= 2
        and acronym not in _COMMON_ACRONYMS
        and not re.search(rf"\({re.escape(acronym)}s?\)|\b{re.escape(acronym)}s?\s+\(", body)
    ]
    if not undefined:
        return None
    shown = ", ".join(sorted(undefined)[:12])
    more = f" and {len(undefined) - 12} more" if len(undefined) > 12 else ""
    return Finding(
        severity="low",
        category="Clarity",
        title=f"{_plural(len(undefined), 'acronym')} never spelled out",
        detail=f"Used more than once without a definition in brackets: {shown}{more}.",
        suggestion='Spell each one out at first use, for example "finite element method (FEM)".',
    )


def abstract_finding(body: str) -> Finding | None:
    """Flag an abstract longer than most journals accept."""
    abstract, found = extract_section(body, "abstract", max_chars=20_000)
    words = len(_WORD_RE.findall(abstract)) if found else 0
    if words <= ABSTRACT_WORD_LIMIT:
        return None
    return Finding(
        severity="medium",
        category="Structure",
        title=f"The abstract is {words} words",
        detail="Many journals set a limit between 150 and 250 words.",
        suggestion="Check the limit in your target journal's author guidelines and trim to fit.",
    )


def math_findings(math_issues: list[str]) -> list[Finding]:
    """Carry the notation warning into the findings list."""
    return [
        Finding(
            severity="low",
            category="Notation",
            title="Mathematical notation without defining words",
            detail=(
                'The text uses mathematical notation but has no phrases such as "where", '
                '"let" or "denotes" that usually introduce a symbol.'
            ),
            suggestion="Define each symbol where it first appears.",
        )
        for issue in math_issues
        if "verify variables are defined" in issue
    ]


def build_findings(
    text: str,
    citation_report: CitationReport,
    math_issues: list[str] | None = None,
    extra: list[Finding] | None = None,
    check_abstract_length: bool = True,
) -> list[Finding]:
    """Run the prose checks on ``text`` and merge them with the other checks.

    ``extra`` carries findings from optional checks (reference verification,
    journal requirements). ``check_abstract_length`` is switched off when a
    journal limit for the abstract is being checked instead. Findings are
    returned most severe first.
    """
    body, _references = split_reference_list(text)
    findings = citation_findings(citation_report)
    findings.extend(extra or [])
    for finding in (
        abstract_finding(body) if check_abstract_length else None,
        long_sentence_finding(body),
        repeated_word_finding(body),
        acronym_finding(body),
    ):
        if finding:
            findings.append(finding)
    findings.extend(math_findings(math_issues or []))
    return sorted(findings, key=lambda finding: SEVERITIES.index(finding.severity))


def count_by_severity(findings: list[Finding]) -> dict[str, int]:
    """Number of findings at each severity."""
    counts = Counter(finding.severity for finding in findings)
    return {severity: counts.get(severity, 0) for severity in SEVERITIES}
