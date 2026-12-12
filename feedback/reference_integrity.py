"""Checks on the reference list that need no network access.

- Malformed DOIs: a syntax check of every DOI the reference list or the .bib
  file gives. A DOI is ``10.`` + a registrant code of four or more digits +
  ``/`` + a suffix. Double prefixes (``https://doi.org/https://doi.org/...``),
  a missing ``10.`` or slash, and dashes or spaces inside are reported.
- Duplicate references: the same DOI, or the same text, in two entries; in a
  .bib file, the same DOI or title and year under two keys that are cited.
- Inconsistent formatting: first authors written in different orders
  ("Smith, J." against "J. Smith"), or DOIs written in different forms. Only
  reported when one form clearly dominates, and only as a suggestion.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from bibtex.bib_matcher import BibEntry, extract_cite_keys, parse_bibtex
from feedback.citation_checker import fold, reference_entries, split_reference_list
from feedback.findings import Finding, Quote

CATEGORY = "References"

_DOI_IN_TEXT_RE = re.compile(
    r"(?P<lead>https?://(?:dx\.)?doi\.org/|\bdoi\b(?!\.org)\s*[:.]?\s*)(?P<doi>[^\s<>\"{}]*)",
    flags=re.IGNORECASE,
)
_VALID_DOI_RE = re.compile(r"^10\.\d{4,9}/[^\s\u2013\u2014\u201c\u201d]+$")
_TRAILING_RE = re.compile(r"[.,;:)\]>'\u2019]+$")
_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}")
_UPPER = "A-Z\u00c0-\u00d6\u00d8-\u00de\u0141\u017b\u0160\u010c\u017d"
_SURNAME_FIRST_RE = re.compile(
    rf"^[{_UPPER}][\w'’\-]+(?:\s[{_UPPER}][\w'’\-]+)?,\s*(?:[{_UPPER}]\.|[{_UPPER}][a-z]+\b)"
)
_INITIALS_FIRST_RE = re.compile(rf"^(?:[{_UPPER}]\.\s?-?){{1,3}}\s?[{_UPPER}][\w'’\-]+")
_VANCOUVER_RE = re.compile(rf"^[{_UPPER}][\w'’\-]+\s[{_UPPER}]{{1,3}}[,.]")
_ORDER_NAMES = {
    "surname-first": "surname first (\u201cSmith, J.\u201d)",
    "initials-first": "initials first (\u201cJ. Smith\u201d)",
    "vancouver": "surname and initials without points (\u201cSmith J\u201d)",
}


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


# ---------------------------------------------------------------------------
# DOI syntax
# ---------------------------------------------------------------------------


def doi_problem(value: str) -> str | None:
    """What is wrong with a DOI string, or ``None`` if its syntax is valid."""
    value = value.strip()
    lowered = value.lower()
    if re.match(r"^(?:https?://(?:dx\.)?doi\.org/|doi\s*:)", lowered):
        return "the DOI prefix appears twice"
    if not value:
        return "the DOI is empty"
    if re.search(r"\s", value):
        return "it contains a space"
    if re.search(r"[\u2013\u2014\u2010\u2011]", value):
        return "it contains a dash that is not a hyphen"
    if not value.startswith("10."):
        return "it does not start with \u201c10.\u201d"
    if "/" not in value:
        return "it has no \u201c/\u201d between the prefix and the suffix"
    prefix, _, suffix = value.partition("/")
    if not re.fullmatch(r"10\.\d{4,9}(?:\.\d+)*", prefix):
        return "the prefix after \u201c10.\u201d should be four or more digits"
    if not suffix:
        return "the part after \u201c/\u201d is missing"
    if not _VALID_DOI_RE.match(value):
        return "it contains characters a DOI cannot have"
    return None


def _dois_in_text(text: str, repair_line_breaks: bool) -> list[tuple[int, str]]:
    """DOIs written in text, as (offset, DOI). Line breaks inside a DOI are repaired if asked."""
    found = []
    for match in _DOI_IN_TEXT_RE.finditer(text):
        doi = match.group("doi")
        end = match.end("doi")
        lead = match.group("lead").lower()
        if lead.startswith("http") and re.match(r"(?:https?://|doi\s*:)", doi, re.IGNORECASE):
            found.append((match.start(), match.group("lead") + doi))
            continue
        # A DOI broken at a line end ("10.1016/" + newline + "j.x") is an extraction artefact.
        if repair_line_breaks and end < len(text) and text[end] == "\n":
            if not doi or doi.endswith(("/", ".", "-", "_")) or "/" not in doi:
                continuation = re.match(r"\n[ \t]*([^\s<>\"{}]+)", text[end:])
                if continuation:
                    doi += continuation.group(1)
        doi = _TRAILING_RE.sub("", doi)
        if doi.count("(") < doi.count(")"):
            doi = doi.rstrip(")")
        if not lead.startswith("http") and not re.search(r"\d", doi):
            continue  # the word "DOI" in a title, not a DOI
        found.append((match.start(), doi))
    return found


def _doi_finding(problems: list[tuple[str, str, str]], confidence: str) -> Finding:
    """``problems`` are (label, DOI as written, what is wrong)."""
    return Finding(
        severity="medium",
        category=CATEGORY,
        title="A DOI is malformed" if len(problems) == 1 else f"{len(problems)} DOIs are malformed",
        detail="A DOI has the form 10.NNNN/suffix. "
        + ("This one" if len(problems) == 1 else "These")
        + " will not resolve as written.",
        quotes=tuple(
            Quote(text=f"{doi}" if doi else "(empty)", location=f"{label}: {problem}")
            for label, doi, problem in problems[:8]
        ),
        suggestion="Copy each DOI from the publisher's page or from doi.org.",
        confidence=confidence,
    )


def doi_findings_from_text(reference_list: str, source_kind: str) -> list[Finding]:
    """Malformed DOIs in a plain-text reference list."""
    pdf = source_kind == "pdf"
    problems = []
    for label, entry in reference_entries(reference_list):
        for _offset, doi in _dois_in_text(entry, repair_line_breaks=pdf):
            problem = doi_problem(doi)
            if problem:
                problems.append((label, doi, problem))
    return [_doi_finding(problems, "medium" if pdf else "high")] if problems else []


def _strip_prefix(value: str) -> tuple[str, bool]:
    stripped = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)", "", value.strip(), flags=re.I)
    return stripped, stripped != value.strip()


def doi_findings_from_bib(entries: list[BibEntry], cited: set[str]) -> list[Finding]:
    """Malformed DOIs, and DOIs with a URL or "doi:" prefix, in cited .bib entries."""
    malformed = []
    prefixed = []
    for entry in entries:
        if cited and entry.key not in cited:
            continue
        value = entry.fields.get("doi")
        if value is None:
            continue
        doi, had_prefix = _strip_prefix(value)
        problem = doi_problem(doi)
        if problem:
            malformed.append((entry.key, value, problem))
        elif had_prefix:
            prefixed.append(entry.key)
    findings = [_doi_finding(malformed, "high")] if malformed else []
    if prefixed:
        findings.append(
            Finding(
                severity="low",
                category=CATEGORY,
                title=(
                    "A doi field includes a link prefix"
                    if len(prefixed) == 1
                    else f"{len(prefixed)} doi fields include a link prefix"
                ),
                detail="These fields start with https://doi.org/ or doi:. Many bibliography "
                "styles add their own prefix, so it may print twice: "
                + ", ".join(prefixed[:12])
                + ".",
                suggestion="Keep only the DOI itself (10.NNNN/...) in the doi field.",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _normalised_doi(text: str) -> str | None:
    for _offset, doi in _dois_in_text(text, repair_line_breaks=False):
        if doi_problem(doi) is None:
            return doi.lower()
    return None


def duplicate_findings_from_entries(entries: list[tuple[str, str]]) -> list[Finding]:
    """Entries that are the same work: same DOI, same text, or nearly the same text."""
    by_doi: dict[str, list[str]] = defaultdict(list)
    by_text: dict[str, list[str]] = defaultdict(list)
    token_sets = []
    for label, text in entries:
        if len(text.split()) < 4:
            continue
        doi = _normalised_doi(text)
        if doi:
            by_doi[doi].append(label)
        tokens = _tokens(text)
        by_text[" ".join(tokens)].append(label)
        years = set(re.findall(r"\b(?:1[6-9]|20)\d{2}\b", text))
        token_sets.append((label, set(tokens), years, len(tokens)))

    texts = {label: set(tokens) for label, tokens, _years, _length in token_sets}
    exact: list[tuple[str, ...]] = []
    shared_doi: list[tuple[str, ...]] = []
    for group in list(by_doi.values()) + list(by_text.values()):
        if len(group) < 2 or tuple(group) in exact or tuple(group) in shared_doi:
            continue
        first = texts[group[0]]
        similar = all(
            len(first & texts[label]) / max(len(first | texts[label]), 1) >= 0.5
            for label in group[1:]
        )
        # Two chapters of one book are sometimes cited with the book's DOI.
        (exact if similar else shared_doi).append(tuple(group))
    exact_pairs = {frozenset(group) for group in exact + shared_doi}

    near: list[tuple[str, str]] = []
    for index, (label, tokens, years, length) in enumerate(token_sets):
        if length < 8:
            continue
        for other_label, other_tokens, other_years, other_length in token_sets[index + 1 :]:
            if other_length < 8 or years != other_years or not years:
                continue
            if abs(length - other_length) > 0.2 * max(length, other_length):
                continue
            if frozenset((label, other_label)) in exact_pairs:
                continue
            overlap = len(tokens & other_tokens) / len(tokens | other_tokens)
            if overlap >= 0.9:
                near.append((label, other_label))

    findings = []
    if exact:
        findings.append(
            Finding(
                severity="high",
                category=CATEGORY,
                title="The same work is listed more than once",
                detail="These entries have the same DOI or the same text: "
                + "; ".join(" and ".join(group) for group in exact[:8])
                + ".",
                suggestion="Keep one entry for each work and update the citations that "
                "point to the others.",
            )
        )
    if shared_doi:
        findings.append(
            Finding(
                severity="medium",
                category=CATEGORY,
                title="Different entries give the same DOI",
                detail="These entries describe different works but share a DOI: "
                + "; ".join(" and ".join(group) for group in shared_doi[:8])
                + ". One of the DOIs is probably copied from another entry, unless they are "
                "chapters of one book cited with the book's DOI.",
                suggestion="Check each DOI against the work it is listed with.",
                confidence="medium",
            )
        )
    if near:
        findings.append(
            Finding(
                severity="medium",
                category=CATEGORY,
                title="Some entries look like the same work",
                detail="These entries differ only slightly: "
                + "; ".join(f"{a} and {b}" for a, b in near[:8])
                + ".",
                suggestion="Check whether each pair is one work listed twice, for example a "
                "preprint and the published version.",
                confidence="medium",
            )
        )
    return findings


def duplicate_findings_from_bib(entries: list[BibEntry], cited: set[str]) -> list[Finding]:
    """Cited .bib entries under different keys with the same DOI, or the same title and year."""
    seen: dict[str, BibEntry] = {}
    for entry in entries:
        if (not cited or entry.key in cited) and entry.key not in seen:
            seen[entry.key] = entry
    by_doi: dict[str, list[str]] = defaultdict(list)
    by_title: dict[tuple[str, str | None], list[str]] = defaultdict(list)
    for key, entry in seen.items():
        doi, _prefixed = _strip_prefix(entry.fields.get("doi", ""))
        if doi and doi_problem(doi) is None:
            by_doi[doi.lower()].append(key)
        title = " ".join(_tokens(re.sub(r"\\[A-Za-z]+|[{}]", "", entry.fields.get("title", ""))))
        if len(title.split()) >= 4:
            by_title[(title, entry.year)].append(key)

    same_doi = [keys for keys in by_doi.values() if len(keys) > 1]
    same_title = [
        keys
        for keys in by_title.values()
        if len(keys) > 1 and not any(set(keys) <= set(group) for group in same_doi)
    ]
    findings = []
    if same_doi:
        findings.append(
            Finding(
                severity="high",
                category=CATEGORY,
                title="The same work is in the .bib file under more than one key",
                detail="These cited keys share a DOI, so the reference list will show the "
                "work twice: " + "; ".join(", ".join(keys) for keys in same_doi[:8]) + ".",
                suggestion="Keep one key for each work and change the citations to use it.",
            )
        )
    if same_title:
        findings.append(
            Finding(
                severity="medium",
                category=CATEGORY,
                title="Some cited .bib entries have the same title and year",
                detail="; ".join(", ".join(keys) for keys in same_title[:8]) + ".",
                suggestion="Check whether each group is one work entered twice.",
                confidence="medium",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Formatting consistency
# ---------------------------------------------------------------------------


def _name_order(entry: str) -> str | None:
    entry = entry.strip()
    if _VANCOUVER_RE.match(entry):
        return "vancouver"
    if _SURNAME_FIRST_RE.match(entry):
        return "surname-first"
    if _INITIALS_FIRST_RE.match(entry):
        return "initials-first"
    return None


def _doi_form(entry: str) -> str | None:
    match = _DOI_IN_TEXT_RE.search(entry)
    if not match:
        return None
    lead = match.group("lead").lower()
    if lead.startswith("http"):
        return "https://doi.org/..."
    return "doi:..." if ":" in lead else "DOI ..."


def formatting_findings(entries: list[tuple[str, str]], minimum: int = 8) -> list[Finding]:
    """Entries whose author order or DOI form differs from the clear majority."""
    findings = []
    for describe, classify, names, title in (
        (
            "first author",
            _name_order,
            _ORDER_NAMES,
            "Author names are written in more than one order",
        ),
        ("DOI", _doi_form, None, "DOIs are written in more than one form"),
    ):
        classified = [(label, text, classify(" ".join(text.split()))) for label, text in entries]
        classified = [item for item in classified if item[2]]
        if len(classified) < (minimum if describe == "first author" else 3):
            continue
        counts = Counter(form for _label, _text, form in classified)
        majority, majority_count = counts.most_common(1)[0]
        if majority_count == len(classified) or majority_count < 0.8 * len(classified):
            continue
        odd = [(label, text, form) for label, text, form in classified if form != majority]
        shown = (names or {}).get(majority, majority)
        findings.append(
            Finding(
                severity="low",
                category=CATEGORY,
                title=title,
                detail=f"{majority_count} of {len(classified)} entries give the {describe} "
                f"as {shown}; {_plural(len(odd), 'entry')} "
                f"{'does' if len(odd) == 1 else 'do'} not.",
                quotes=tuple(
                    Quote(text=" ".join(text.split())[:200], location=label)
                    for label, text, _form in odd[:4]
                ),
                suggestion="Format these entries like the others, or let a reference manager "
                "apply the journal's style.",
                confidence="medium",
            )
        )
    return findings


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def _bibitem_entries(source: str) -> list[tuple[str, str]]:
    end = source.find("\\end{thebibliography}")
    parts = _BIBITEM_RE.split(source if end == -1 else source[:end])
    return [
        (key.strip(), body)
        for key, body in zip(parts[1::2], parts[2::2], strict=False)
        if body.strip()
    ]


def reference_integrity_findings(
    text: str, check_text: str, source_kind: str, bib_text: str = ""
) -> list[Finding]:
    """DOI syntax, duplicate and formatting findings for the manuscript's references."""
    findings: list[Finding] = []
    if bib_text.strip():
        cited = set(extract_cite_keys(check_text))
        cited = set() if "*" in cited else cited
        entries = parse_bibtex(bib_text)
        findings.extend(doi_findings_from_bib(entries, cited))
        findings.extend(duplicate_findings_from_bib(entries, cited))
        return findings

    if source_kind == "tex" and "\\bibitem" in check_text:
        source = re.sub(r"(?<!\\)%.*", "", check_text)
        entries_text = _bibitem_entries(source)
        problems = []
        for key, body in entries_text:
            for _offset, doi in _dois_in_text(body.replace("\\_", "_"), repair_line_breaks=False):
                problem = doi_problem(doi)
                if problem:
                    problems.append((key, doi, problem))
        if problems:
            findings.append(_doi_finding(problems, "high"))
        findings.extend(duplicate_findings_from_entries(entries_text))
        return findings

    _body, reference_list = split_reference_list(text)
    if not reference_list:
        return findings
    entries = reference_entries(reference_list)
    findings.extend(doi_findings_from_text(reference_list, source_kind))
    findings.extend(duplicate_findings_from_entries(entries))
    findings.extend(formatting_findings(entries))
    return findings
