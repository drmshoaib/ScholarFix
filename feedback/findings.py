"""Turn the individual checks into one prioritised list of findings.

A finding is what the author reads: a severity, a plain title, the evidence
(quoted sentences where the check has them) and a suggested action.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from feedback.citation_checker import CitationReport, split_reference_list
from utils.sections import extract_section, section_at
from utils.text_metrics import split_sentences

if TYPE_CHECKING:
    from parsers.quality import ExtractionQuality

SEVERITIES = ("high", "medium", "low")
SEVERITY_LABELS = {
    "high": "Fix before submitting",
    "medium": "Worth checking",
    "low": "Suggestions",
}
CONFIDENCES = ("high", "medium", "low")
CONFIDENCE_LABELS = {
    "high": "",
    "medium": "Probably right; check before changing anything",
    "low": "Uncertain; treat as a prompt to look",
}
EXTRACTION_CATEGORY = "Reading the file"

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
    "HTTPS", "PHD", "MSC", "BSC", "OK", "AM", "PM", "AD", "BC", "BCE", "CE", "CEO", "IEEE",
    "ACM", "NASA", "MIT", "ID", "TV", "AI", "SD", "SE", "CI", "UTC", "GMT", "AU", "GPS", "CPU",
    "GPU", "RAM", "USB", "LED", "UV", "HTML", "XML", "JSON", "CSV", "API", "SQL", "ISO", "SI",
    "MB", "GB", "TB", "KB", "WHO", "NHS", "HIV", "AIDS", "COVID", "SARS", "LGBT", "LGBTQ",
}  # fmt: skip
# Ordinary words written in capitals for emphasis or in search strings ("AND", "NOT").
_CAPITALISED_WORDS = {
    "A", "AN", "AND", "OR", "NOT", "NO", "YES", "THE", "ALL", "ANY", "FOR", "BUT", "WITH",
    "FROM", "INTO", "ONLY", "ONE", "TWO", "NEW", "OLD", "HIGH", "LOW", "TRUE", "FALSE", "IF",
    "THEN", "ELSE", "END", "IS", "ARE", "WAS", "BE", "TO", "OF", "IN", "ON", "AT", "BY", "AS",
    "IT", "WE", "DO", "SO", "UP", "OUT", "NOTE", "NB", "PS", "ET", "AL",
}  # fmt: skip
_ROMAN_NUMERAL_RE = re.compile(r"^M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$")
# E-mail addresses start matching only at the start of a token, which keeps the scan linear.
_NOT_PROSE_RE = re.compile(
    r"(?<!\S)[^\s@]*@\S+|https?://\S+|www\.\S+|\b10\.\d{4,9}/\S+|\b(?:doi|DOI):\s*\S+"
)
_BACK_MATTER_HEADING_RE = re.compile(
    r"^[ \t]*(?:§+[ \t]*)?(?:\d+\.?[ \t]+)?(?:acknowledge?ments?|funding(?: information)?"
    r"|author contributions?|conflicts? of interest|competing interests?|declarations?"
    r"|data availability(?: statement)?|ethics(?: statement)?)[ \t]*:?[ \t]*$",
    flags=re.IGNORECASE | re.MULTILINE,
)
_APPENDIX_HEADING_RE = re.compile(
    r"^[ \t]*(?:§+[ \t]*)?(?:Appendix|APPENDIX|Appendices|APPENDICES)\b", flags=re.MULTILINE
)
_LATEX_ACRONYM_RE = re.compile(
    r"\\newacronym\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*\{([^{}]*)\}"
    r"|\\acro\s*\{([^{}]*)\}"
    r"|\\DeclareAcronym\s*\{[^{}]*\}\s*\{[^{}]*short\s*=\s*([^,}]*)"
)


@dataclass(frozen=True)
class Quote:
    """A passage from the manuscript that supports a finding."""

    text: str
    location: str = ""


@dataclass(frozen=True)
class Finding:
    """One item of feedback for the author.

    ``confidence`` says how sure the check is that the problem is real:
    ``high`` when the evidence is unambiguous, ``medium`` or ``low`` when a
    pattern could also be something else or the text was not read cleanly.
    """

    severity: str
    category: str
    title: str
    detail: str = ""
    quotes: tuple[Quote, ...] = ()
    suggestion: str = ""
    confidence: str = "high"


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


def _lower(severity: str) -> str:
    return SEVERITIES[min(SEVERITIES.index(severity) + 1, len(SEVERITIES) - 1)]


def _with_note(detail: str, note: str) -> str:
    return f"{detail} {note}".strip() if note not in detail else detail


def citation_findings(report: CitationReport) -> list[Finding]:
    """Findings for each citation issue in the report.

    An issue recorded with less than high confidence is reported one step
    less severely, with a note saying why.
    """
    findings = []
    confidences = report.issue_confidence or ["high"] * len(report.issues)
    for kind, message, confidence in zip(
        report.issue_kinds, report.issues, confidences, strict=True
    ):
        severity, title, suggestion = _CITATION_FINDINGS[kind]
        detail = message
        if confidence != "high":
            severity = _lower(severity)
            if report.numeric_from_superscripts and kind in ("missing", "uncited"):
                detail = _with_note(
                    detail,
                    "Citations were read from superscript numbers, which can also be "
                    "footnote markers or numbers lost in conversion.",
                )
        findings.append(
            Finding(
                severity=severity,
                category="Citations",
                title=title,
                detail=detail,
                suggestion=suggestion,
                confidence=confidence,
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
    count = 0
    for match in _REPEATED_WORD_RE.finditer(body):
        if match.group(1).lower() in _ALLOWED_REPEATS:
            continue
        count += 1
        if len(quotes) < _MAX_QUOTES:
            start, end = max(match.start() - 45, 0), min(match.end() + 45, len(body))
            snippet = " ".join(body[start:end].split())
            location = section_at(body, match.start()) or ""
            quotes.append(Quote(text=f"…{snippet}…", location=location))
    if not count:
        return None
    return Finding(
        severity="medium",
        category="Clarity",
        title=f"{_plural(count, 'repeated word')}",
        detail="The same word appears twice in a row.",
        quotes=tuple(quotes[:_MAX_QUOTES]),
        suggestion="Delete the repeated word.",
    )


def _acronym_scope(body: str) -> str:
    """The prose to scan for acronyms: no title block, back matter, addresses or links."""
    abstract = re.search(r"^[ \t]*(?:§+[ \t]*)?abstract\b", body, flags=re.IGNORECASE | re.M)
    if abstract and abstract.start() < 0.25 * len(body):
        body = body[abstract.start() :]  # author names and affiliations come before it
    # Acknowledgements and declarations run to the end of the body or to an appendix.
    back = _BACK_MATTER_HEADING_RE.search(body)
    if back:
        appendix = _APPENDIX_HEADING_RE.search(body, back.end())
        body = body[: back.start()] + (body[appendix.start() :] if appendix else "")
    return _NOT_PROSE_RE.sub(" ", body)


# The usual ways of introducing an acronym. Each pattern captures the acronym, so one pass over
# the text finds every definition; searching the text once per acronym took minutes on a text
# with thousands of them (SEC-1). An acronym is always a whole run of capitals here, because
# what follows it ("s", a space, a bracket or punctuation) cannot be a capital.
_DEFINED_BEFORE_RE = re.compile(r"\b([A-Z]{2,5})s?\s+\(")  # "FEM (finite element method)"
_DEFINED_AFTER_WORD_RE = re.compile(
    r"\b(?:called|termed|known as|referred to as|abbreviated(?: as)?|denoted(?: by)?)"
    r"\s+(?:the\s+)?([A-Z]{2,5})\b"
)
_DEFINED_IN_LIST_RE = re.compile(
    r"^[ \t]*([A-Z]{2,5})s?\s*(?:[:=\u2013\u2014]|\s-\s)", flags=re.MULTILINE
)
_DEFINED_STANDS_FOR_RE = re.compile(
    r"\b([A-Z]{2,5})\s+(?:stands for|is short for|is an abbreviation)"
)
# In brackets: "finite element method (FEM)", "(hereafter FEM)", "(see text; FEM)". The text
# between "(" and the acronym must match _BRACKET_LEAD_RE.
_BRACKET_GROUP_RE = re.compile(r"\(([^()]*)")
_ACRONYM_THEN_CLOSE_RE = re.compile(r"(?=([A-Z]{2,5})s?\s*[),;])")
_BRACKET_LEAD_RE = re.compile(
    r"(?:[^()]{0,40}[\s,;:])?(?:hereafter|henceforth|herein|here|i\.e\.|or)?[\s,]*"
)


def _defined_acronyms(body: str) -> set[str]:
    """Acronyms the text introduces, in any of the usual ways."""
    defined: set[str] = set()
    for pattern in (
        _DEFINED_BEFORE_RE,
        _DEFINED_AFTER_WORD_RE,
        _DEFINED_IN_LIST_RE,
        _DEFINED_STANDS_FOR_RE,
    ):
        defined.update(match.group(1) for match in pattern.finditer(body))
    for group in _BRACKET_GROUP_RE.finditer(body):
        start, end = group.start(1), group.end(1)
        # The character after the group is ")" or "(" (or the end), so it is included: ")"
        # can close the definition.
        for candidate in _ACRONYM_THEN_CLOSE_RE.finditer(body, start, min(end + 1, len(body))):
            if _BRACKET_LEAD_RE.fullmatch(body, start, candidate.start()):
                defined.add(candidate.group(1))
    return defined


def latex_defined_acronyms(source: str) -> set[str]:
    """Acronyms defined with the ``glossaries`` or ``acro`` packages in LaTeX source."""
    defined = set()
    for match in _LATEX_ACRONYM_RE.finditer(source or ""):
        value = next((group for group in match.groups() if group), "").strip()
        if value:
            defined.add(value)
    return defined


def acronym_finding(body: str, defined: set[str] | None = None) -> Finding | None:
    """Flag acronyms used repeatedly but never introduced.

    Roman numerals, ordinary words in capitals ("NOT"), units and widely known
    abbreviations are left out, as are the title block, acknowledgements and
    funding statements, e-mail addresses, links and DOIs. ``defined`` lists
    acronyms defined elsewhere, such as in a LaTeX glossary.
    """
    scope = _acronym_scope(body)
    counts: Counter[str] = Counter()
    for line in scope.splitlines():
        letters = [char for char in line if char.isalpha()]
        if letters and all(char.isupper() for char in letters):
            continue  # an upper-case heading, not an acronym
        counts.update(match.group().rstrip("s") for match in _ACRONYM_RE.finditer(line))

    introduced = _defined_acronyms(body) if counts else set()
    undefined = [
        acronym
        for acronym, count in counts.items()
        if count >= 2
        and len(acronym) >= 2
        and acronym not in _COMMON_ACRONYMS
        and acronym not in _CAPITALISED_WORDS
        and acronym not in (defined or set())
        and not _ROMAN_NUMERAL_RE.match(acronym)
        and acronym not in introduced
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
        confidence="medium",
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


_QUALITY_NOTE = (
    "The text was not read cleanly from the file, so check this against your manuscript "
    "before acting on it."
)


def extraction_finding(quality: ExtractionQuality) -> Finding | None:
    """A finding that explains an extraction problem, or ``None`` if the text is good."""
    if quality is None or quality.level == "good":
        return None
    if quality.source == "tex":
        suggestion = (
            "Paste the included files into the main .tex file and upload it again, or upload "
            "a Word version, so that every part of the manuscript is checked."
        )
    elif quality.source == "docx":
        suggestion = "Check the extracted text below. If it is garbled, upload a LaTeX version."
    else:
        suggestion = (
            "Upload the Word or LaTeX version of the manuscript. PDFs, especially scanned or "
            "two-column ones, often lose text when they are read."
        )
    reasons = " ".join(quality.reasons)
    return Finding(
        severity="medium",
        category=EXTRACTION_CATEGORY,
        title=quality.summary(),
        detail=(f"{reasons} Findings that depend on the text are shown as less certain.").strip(),
        suggestion=suggestion,
        confidence="high",
    )


def apply_extraction_quality(
    findings: list[Finding], quality: ExtractionQuality | None
) -> list[Finding]:
    """Soften findings drawn from text that was not read cleanly.

    With a fair or poor rating, nothing is presented as a definite must-fix:
    high findings become medium, with a note. With a poor rating, medium
    clarity findings (which broken text produces easily) become low. A
    finding that explains the extraction problem is added first.
    """
    if quality is None or quality.level == "good":
        return findings
    confidence = "low" if quality.level == "poor" else "medium"
    softened = []
    for finding in findings:
        if finding.category == EXTRACTION_CATEGORY:
            softened.append(finding)
            continue
        weaker = CONFIDENCES[
            max(CONFIDENCES.index(finding.confidence), CONFIDENCES.index(confidence))
        ]
        broken_prose = quality.level == "poor" and finding.category == "Clarity"
        if finding.severity == "high" or (broken_prose and finding.severity == "medium"):
            finding = replace(
                finding,
                severity=_lower(finding.severity),
                detail=_with_note(finding.detail, _QUALITY_NOTE),
                confidence=weaker,
            )
        else:
            finding = replace(finding, confidence=weaker)
        softened.append(finding)
    notice = extraction_finding(quality)
    return ([notice] if notice else []) + softened


def build_findings(
    text: str,
    citation_report: CitationReport,
    math_issues: list[str] | None = None,
    extra: list[Finding] | None = None,
    check_abstract_length: bool = True,
    *,
    quality: ExtractionQuality | None = None,
    check_text: str | None = None,
    source_kind: str | None = None,
    bib_text: str | None = None,
) -> list[Finding]:
    """Run the prose checks on ``text`` and merge them with the other checks.

    ``extra`` carries findings from optional checks (reference verification,
    journal requirements). ``check_abstract_length`` is switched off when a
    journal limit for the abstract is being checked instead.

    The keyword arguments are optional. ``check_text`` (the LaTeX source for a
    .tex upload, otherwise the extracted text) together with ``source_kind``
    (``"pdf"``, ``"docx"`` or ``"tex"``) switches on the integrity checks in
    ``feedback.integrity``: figure, table and equation references, caption
    numbering, DOI syntax, duplicate references, reference formatting and
    spelling consistency. ``bib_text`` is the uploaded .bib file, if any.
    ``quality`` is the extraction rating; when it is not good, findings are
    softened and a finding explaining the problem is added.

    Findings are returned most severe first.
    """
    body, _references = split_reference_list(text)
    findings = citation_findings(citation_report)
    findings.extend(extra or [])
    if check_text is not None and source_kind:
        from feedback.integrity import integrity_findings

        findings.extend(
            integrity_findings(
                text,
                check_text,
                source_kind=source_kind,
                bib_text=bib_text or "",
                quality=quality,
            )
        )
    defined = latex_defined_acronyms(check_text) if source_kind == "tex" and check_text else None
    for finding in (
        abstract_finding(body) if check_abstract_length else None,
        long_sentence_finding(body),
        repeated_word_finding(body),
        acronym_finding(body, defined),
    ):
        if finding:
            findings.append(finding)
    findings.extend(math_findings(math_issues or []))
    findings = apply_extraction_quality(findings, quality)
    return sorted(findings, key=lambda finding: SEVERITIES.index(finding.severity))


def count_by_severity(findings: list[Finding]) -> dict[str, int]:
    """Number of findings at each severity."""
    counts = Counter(finding.severity for finding in findings)
    return {severity: counts.get(severity, 0) for severity in SEVERITIES}
