"""References to figures, tables and equations, and the numbering of captions.

Two sources of evidence are used:

- LaTeX source: ``\\ref``-family commands are compared with ``\\label``
  definitions. A reference to an undefined label prints as "??", so the
  evidence is exact. Labels defined twice, and labelled figures and tables
  that nothing refers to, are reported too.
- Plain text (PDF and Word): captions ("Figure 3.", "Table 2:", "TABLE II")
  are found at the start of paragraphs and compared with mentions in the text
  ("Fig. 3", "Figures 2–4", "Eq. (5)"). A problem is reported only when the
  captions themselves show that caption detection worked for that series:
  at least two captions, numbered from 1 without large gaps.

Mentions of figures in other works ("Fig. 3 of Smith et al. (2020)",
"[12, Fig. 3]") and supplementary figures ("Fig. S2") are left out.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from feedback.findings import Finding, Quote
from utils.sections import section_at

CATEGORY = "Figures and tables"

_KIND_NAMES = {"figure": "Figure", "table": "Table", "equation": "Equation"}

# --- plain text -------------------------------------------------------------

_NUMBER = r"(?:[A-Z]\.?)?\d{1,3}(?:\.\d{1,3})?[a-z]?(?:\s?\([a-z]\))?"
_SEPARATOR = r"\s*(?:,|and|&|\u2013|\u2014|-|to)\s*"
_MENTION_RE = re.compile(
    rf"(?P<prefix>(?:Supplementary|Suppl\.|Supporting|Extended\s+Data|Appendix)\s+)?"
    rf"\b(?P<kind>Figures?|Figs?\.?|Tables?|Tabs?\.)\s*(?P<list>{_NUMBER}(?:{_SEPARATOR}{_NUMBER})*)"
    r"|\b(?P<rkind>Tables?|TABLES?)\s+(?P<roman>[IVXL]{1,6})\b(?![a-z])",
    flags=re.IGNORECASE,
)
_EQUATION_MENTION_RE = re.compile(
    r"\b(?:Eqs?\.|Equations?|eqs?\.|equations?)\s*~?\s*\(?(?P<first>\d{1,3})\)?"
    r"(?:\s*(?P<sep>,|and|&|\u2013|-|to)\s*\(?(?P<second>\d{1,3})\)?)?"
)
_CAPTION_RE = re.compile(
    r"^[ \t]*(?P<kind>Figure|Fig\.?|FIGURE|FIG\.?|Table|TABLE|Tab\.)\s*"
    r"(?P<number>(?:[A-Z]\.?)?\d{1,3}(?:\.\d{1,3})?|[IVXL]{1,6})"
    r"(?P<after>[^\n]*)$",
    flags=re.MULTILINE,
)
_LEADER_RE = re.compile(r"\.{4,}|(?:\.\s){4,}|\t\d+\s*$|\s{4,}\d+\s*$")
_EQUATION_TAG_RE = re.compile(r"^(?P<line>[^\n]*?)\((?P<number>\d{1,3})\)[ \t]*$", re.MULTILINE)
_MATH_HINT_RE = re.compile(r"\[equation\]|[=<>≤≥∑∫∂√±×·∇]|\\[a-z]+")
_FOREIGN_AFTER_RE = re.compile(
    r"^\s*(?:of|in|from)\s+(?:ref\.?|refs\.?|reference|\[|\(|[A-Z][\w'’\-]+"
    r"(?:\s+et\s+al\.?|\s+and\s+[A-Z][\w'’\-]+|\s*\(|,?\s+\d{4}))",
)
_FOREIGN_BEFORE_RE = re.compile(
    r"(?:\b(?:their|his|her|its)\s+|\d{4}[a-z]?,\s*(?:see\s+)?|et al\.?,?\s+"
    r"|\[\d+(?:[,\u2013-]\d+)*,\s*|\bref\.\s*\d+,?\s*)$",
    flags=re.IGNORECASE,
)
_LINE_WINDOW = 400  # characters examined either side of a mention or caption
# More references to missing captions than this suggests the captions were not read.
_MAX_MISSING = 5
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50}


@dataclass(frozen=True)
class _Item:
    kind: str  # figure, table or equation
    series: str  # "" for the main series, "A" for appendix figures, "2" for chapter 2
    number: int


def _roman(value: str) -> int | None:
    total = 0
    previous = 0
    for char in reversed(value.upper()):
        current = _ROMAN_VALUES.get(char)
        if current is None:
            return None
        total = total - current if current < previous else total + current
        previous = max(previous, current)
    return total or None


def _kind(word: str) -> str:
    return "table" if word.lower().startswith("tab") else "figure"


def _parse_number(token: str) -> tuple[str, int] | None:
    """``"3a"`` -> ("", 3); ``"A1"`` -> ("A", 1); ``"2.3"`` -> ("2", 3); ``"S1"`` -> None."""
    token = re.sub(r"\s?\([a-z]\)$", "", token.strip())
    token = re.sub(r"(?<=\d)[a-z]$", "", token)
    match = re.fullmatch(
        r"(?:(?P<letter>[A-Z])\.?)?(?P<first>\d{1,3})(?:\.(?P<second>\d{1,3}))?", token
    )
    if not match:
        return None
    if match.group("letter") == "S":
        return None  # supplementary material is not in the manuscript
    if match.group("second"):
        return f"{match.group('letter') or ''}{match.group('first')}", int(match.group("second"))
    return match.group("letter") or "", int(match.group("first"))


def _expand_list(text: str) -> list[tuple[str, int]]:
    """Numbers in "2, 3 and 5" or "2–4", as (series, number) pairs."""
    parts = re.split(r"(\s*(?:,|and|&|\u2013|\u2014|-|to)\s*)", text)
    numbers: list[tuple[str, int]] = []
    pending_range = False
    for part in parts:
        if not part.strip():
            continue
        if re.fullmatch(r"\s*(?:\u2013|\u2014|-|to)\s*", part):
            pending_range = True
            continue
        if re.fullmatch(r"\s*(?:,|and|&)\s*", part):
            pending_range = False
            continue
        parsed = _parse_number(part)
        if parsed is None:
            pending_range = False
            continue
        if pending_range and numbers and numbers[-1][0] == parsed[0]:
            start = numbers[-1][1]
            if 0 < parsed[1] - start <= 30:
                numbers.extend((parsed[0], value) for value in range(start + 1, parsed[1] + 1))
        else:
            numbers.append(parsed)
        pending_range = False
    return numbers


def _is_foreign(text: str, start: int, end: int) -> bool:
    """Whether a mention refers to a figure in another work."""
    before = text[max(start - 40, 0) : start]
    after = text[end : end + 60]
    return bool(_FOREIGN_BEFORE_RE.search(before) or _FOREIGN_AFTER_RE.match(after))


def _snippet(text: str, start: int, end: int, width: int = 70) -> str:
    left = max(text.rfind("\n\n", max(start - width, 0), start), start - width, 0)
    right = min(end + width, len(text))
    next_break = text.find("\n\n", end)
    if next_break != -1:
        right = min(right, next_break)
    snippet = " ".join(text[left:right].split())
    prefix = "…" if left > 0 and text[left - 1] not in "\n" else ""
    suffix = "…" if right < len(text) and text[right : right + 2] != "\n\n" else ""
    return f"{prefix}{snippet}{suffix}"


def _location(text: str, offset: int) -> str:
    return section_at(text, offset) or ""


def _starts_paragraph(text: str, start: int) -> bool:
    """Whether a line begins a paragraph: a blank line or a finished sentence comes before it."""
    window = max(start - _LINE_WINDOW, 0)
    before = text[window:start].rstrip(" \t")
    if window and "\n" not in before:
        return False  # within a very long line
    if not before:
        return True
    previous = before[:-1] if before.endswith("\n") else before
    if not previous.strip() or previous.endswith("\n"):
        return True
    return bool(re.search(r"[.!?:]\s*$", previous.rsplit("\n", 1)[-1]))


def _is_caption(text: str, match: re.Match) -> bool:
    """Whether a line starting "Figure 3" or "Table 2" is a caption rather than a sentence."""
    after = match.group("after")
    if _LEADER_RE.search(match.group(0)) or re.search(r"\bcontinued\b|\bcont\.", after, re.I):
        return False
    labelled = re.match(r"^\s*[.:|\u2014\u2013\-]\s*\S", after) or not after.strip()
    titled = re.match(r"^\s+[A-Z(\[]", after) and not re.match(r"^\s+\([a-z]\)\s+[a-z]", after)
    return bool(labelled or titled) and _starts_paragraph(text, match.start())


def find_captions(text: str) -> dict[_Item, list[tuple[int, str]]]:
    """Captions found at the start of paragraphs: item -> [(offset, caption text)]."""
    captions: dict[_Item, list[tuple[int, str]]] = defaultdict(list)
    for match in _CAPTION_RE.finditer(text):
        if not _is_caption(text, match):
            continue
        kind = _kind(match.group("kind"))
        raw = match.group("number")
        if re.fullmatch(r"[IVXL]+", raw):
            if kind != "table":
                continue
            value = _roman(raw)
            parsed = ("", value) if value else None
        else:
            parsed = _parse_number(raw)
        if parsed is None:
            continue
        item = _Item(kind, *parsed)
        captions[item].append((match.start(), " ".join(match.group("after").split())))
    return captions


def find_mentions(text: str, caption_offsets: set[int]) -> dict[_Item, list[int]]:
    """Mentions of figures and tables outside captions: item -> [offsets]."""
    mentions: dict[_Item, list[int]] = defaultdict(list)
    for match in _MENTION_RE.finditer(text):
        # Only a short stretch around the mention is examined, so that very long lines
        # (text extracted without line breaks) are not scanned again for every mention.
        window = max(match.start() - _LINE_WINDOW, 0)
        line_start = text.rfind("\n", window, match.start()) + 1 or window
        if line_start in caption_offsets and not text[line_start : match.start()].strip():
            continue  # the caption's own label
        line_end = text.find("\n", match.end(), match.end() + _LINE_WINDOW)
        line = text[line_start : line_end if line_end != -1 else match.end() + _LINE_WINDOW]
        if _LEADER_RE.search(line):
            continue  # an entry in a list of figures
        if match.group("prefix") or _is_foreign(text, match.start(), match.end()):
            continue
        if match.group("roman"):
            value = _roman(match.group("roman"))
            if value:
                mentions[_Item("table", "", value)].append(match.start())
            continue
        kind = _kind(match.group("kind"))
        for series, number in _expand_list(match.group("list")):
            mentions[_Item(kind, series, number)].append(match.start())
    return mentions


def _name(item: _Item) -> str:
    label = _KIND_NAMES[item.kind]
    if item.kind == "equation":
        return f"{label} ({item.number})"
    if item.series.isdigit():
        return f"{label} {item.series}.{item.number}"
    return f"{label} {item.series}{item.number}"


def _plural_kind(kind: str) -> str:
    return {"figure": "Figures", "table": "Tables", "equation": "Equations"}[kind]


def plain_text_findings(text: str, source_kind: str = "pdf") -> list[Finding]:
    """Findings for figure, table and equation references in extracted text."""
    captions = find_captions(text)
    caption_offsets = {
        text.rfind("\n", 0, offset) + 1 for entries in captions.values() for offset, _ in entries
    }
    mentions = find_mentions(text, caption_offsets)
    findings: list[Finding] = []
    certain = "high" if source_kind == "docx" else "medium"

    series_keys = {(item.kind, item.series) for item in captions}
    for kind, series in sorted(series_keys):
        numbers = sorted(
            item.number for item in captions if (item.kind, item.series) == (kind, series)
        )
        if len(numbers) < 2 or numbers[0] != 1:
            continue  # too little evidence that captions were found reliably
        highest = numbers[-1]
        gaps = [number for number in range(1, highest) if number not in numbers]
        if len(gaps) > highest // 2:
            continue
        in_series = {
            item: offsets
            for item, offsets in mentions.items()
            if (item.kind, item.series) == (kind, series)
        }
        cited_gaps = [n for n in gaps if _Item(kind, series, n) in in_series]
        silent_gaps = [n for n in gaps if n not in cited_gaps]
        beyond = sorted(item.number for item in in_series if item.number > highest)
        if len(cited_gaps) + len(beyond) > _MAX_MISSING:
            continue  # too many to be slips: the captions were probably not extracted

        for number in cited_gaps + beyond:
            item = _Item(kind, series, number)
            offset = in_series[item][0]
            first, last = _name(_Item(kind, series, 1)), _name(_Item(kind, series, highest))
            where = f"Captions run from {first} to {last}" + (
                ", and this number is missing from them." if number < highest else "."
            )
            findings.append(
                Finding(
                    severity="medium",
                    category=CATEGORY,
                    title=f"{_name(item)} is referred to, but no caption for it was found",
                    detail=where,
                    quotes=(Quote(_snippet(text, offset, offset + 12), _location(text, offset)),),
                    suggestion=(
                        f"Check that {_name(item)} exists and is numbered correctly, or correct "
                        "the reference. If its caption is part of an image, ignore this."
                    ),
                    confidence=certain if number < highest else "medium",
                )
            )
        if silent_gaps:
            names = ", ".join(_name(_Item(kind, series, n)) for n in silent_gaps)
            findings.append(
                Finding(
                    severity="medium",
                    category=CATEGORY,
                    title=f"{_plural_kind(kind)} are numbered with a gap",
                    detail=f"No caption or mention was found for {names}, although later "
                    f"{_plural_kind(kind).lower()} have captions.",
                    suggestion="Renumber the captions and the references to them so that they "
                    "run without gaps.",
                    confidence=certain,
                )
            )

        repeated = [
            (item, entries)
            for item, entries in captions.items()
            if (item.kind, item.series) == (kind, series)
            and len({caption.lower() for _offset, caption in entries}) > 1
        ]
        for item, entries in repeated:
            findings.append(
                Finding(
                    severity="medium",
                    category=CATEGORY,
                    title=f"Two different captions are numbered {_name(item)}",
                    detail="The same number is used for more than one "
                    f"{_KIND_NAMES[kind].lower()}.",
                    quotes=tuple(
                        Quote(_snippet(text, offset, offset + 10), _location(text, offset))
                        for offset, _caption in entries[:3]
                    ),
                    suggestion=f"Renumber the {_plural_kind(kind).lower()} and update the "
                    "references to them.",
                    confidence=certain,
                )
            )

        uncited = [number for number in numbers if _Item(kind, series, number) not in in_series]
        if uncited and len(uncited) < len(numbers):
            names = ", ".join(_name(_Item(kind, series, n)) for n in uncited)
            findings.append(
                Finding(
                    severity="medium" if source_kind == "docx" else "low",
                    category=CATEGORY,
                    title=(
                        f"{len(uncited)} {_plural_kind(kind).lower()} are never referred to"
                        if len(uncited) > 1
                        else f"{_name(_Item(kind, series, uncited[0]))} is never referred to"
                    )
                    + " in the text",
                    detail=f"A caption was found for {names}, but no mention of "
                    f"{'them' if len(uncited) > 1 else 'it'} in the text.",
                    suggestion="Refer to every figure and table in the text; most journals "
                    "require it.",
                    confidence="medium",
                )
            )

    findings.extend(_equation_findings(text))
    return findings


def _equation_findings(text: str) -> list[Finding]:
    """Equation references beyond the numbered equations, when the numbering is clear."""
    tags = []
    for match in _EQUATION_TAG_RE.finditer(text):
        line = match.group("line")
        if not line.strip() or _MATH_HINT_RE.search(line):
            tags.append(int(match.group("number")))
    distinct = sorted(set(tags))
    if len(distinct) < 3 or distinct != list(range(1, len(distinct) + 1)):
        return []
    highest = distinct[-1]
    findings = []
    seen = set()
    for match in _EQUATION_MENTION_RE.finditer(text):
        if _is_foreign(text, match.start(), match.end()):
            continue
        numbers = [int(match.group("first"))]
        if match.group("second"):
            numbers.append(int(match.group("second")))
        for number in numbers:
            if number > highest and number not in seen:
                seen.add(number)
                findings.append(
                    Finding(
                        severity="medium",
                        category=CATEGORY,
                        title=f"Equation ({number}) is referred to, but equations are "
                        f"numbered only up to ({highest})",
                        detail="No equation with this number was found.",
                        quotes=(
                            Quote(
                                _snippet(text, match.start(), match.end()),
                                _location(text, match.start()),
                            ),
                        ),
                        suggestion="Check the equation number in the reference.",
                        confidence="medium",
                    )
                )
    return findings


# --- LaTeX ------------------------------------------------------------------

_LABEL_RE = re.compile(r"\\label\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}")
_REF_RE = re.compile(
    r"\\(?P<cmd>ref|eqref|autoref|Autoref|cref|Cref|cpageref|Cpageref|pageref|vref|Vref|nameref"
    r"|Nameref|subref|labelcref|namecref|nameCref|crefrange|Crefrange|cpagerefrange)\*?"
    r"\s*\{(?P<keys>[^{}]+)\}(?:\s*\{(?P<second>[^{}]+)\})?"
    r"|\\hyperref\s*\[(?P<hyper>[^\]]+)\]"
)
_OPTION_LABEL_RE = re.compile(r"[\[,]\s*label\s*=\s*\{?([^,{}\]\s]+)\}?")
_ANY_ARGUMENT_RE = re.compile(r"\\[A-Za-z@]+\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}")
_FLOAT_RE = re.compile(
    r"\\begin\{(?P<env>figure\*?|table\*?|wrapfigure|wraptable|sidewaysfigure|sidewaystable"
    r"|SCfigure|longtable)\}(?P<body>.*?)\\end\{(?P=env)\}",
    flags=re.DOTALL,
)
_HARD_CODED_RE = re.compile(r"\b(?P<kind>Figure|Fig\.|Table)~?\s*(?P<number>\d{1,3})\b(?!\.\d)")
_LATEX_SECTION_RE = re.compile(r"\\(?:sub)*section\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}")


def _strip_latex_comments(source: str) -> str:
    """Comments removed; line breaks are kept so that line numbers stay correct."""
    source = re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", source)
    return re.sub(
        r"\\iffalse\b.*?\\fi\b",
        lambda match: "\n" * match.group().count("\n"),
        source,
        flags=re.DOTALL,
    )


def _line_location(source: str, offset: int) -> str:
    line = source.count("\n", 0, offset) + 1
    section = None
    for match in _LATEX_SECTION_RE.finditer(source, 0, offset):
        section = match.group(1).strip()
    return f"line {line}" + (f", in \u201c{section}\u201d" if section else "")


def _line_text(source: str, offset: int) -> str:
    start = source.rfind("\n", 0, offset) + 1
    end = source.find("\n", offset)
    line = source[start : end if end != -1 else len(source)].strip()
    return line if len(line) <= 200 else line[:199] + "…"


def latex_findings(source: str, incomplete: bool = False) -> list[Finding]:
    """Findings for labels and references in LaTeX source.

    ``incomplete`` is true when the source includes files that were not
    uploaded; labels may then be defined where they cannot be seen.
    """
    source = _strip_latex_comments(source)
    begin = source.find("\\begin{document}")
    preamble = source[:begin] if begin != -1 else ""
    labels = Counter(key.strip() for key in _LABEL_RE.findall(source) if "#" not in key)
    # Labels given as an option, e.g. \begin{lstlisting}[label=lst:x] or tcolorbox, count too.
    option_labels = {key.strip() for key in _OPTION_LABEL_RE.findall(source) if "#" not in key}
    references: dict[str, int] = {}
    for match in _REF_RE.finditer(source):
        groups = [match.group("keys"), match.group("second"), match.group("hyper")]
        for group in groups:
            for key in (group or "").split(","):
                key = key.strip()
                if key and "#" not in key:
                    references.setdefault(key, match.start())

    # Labels that macros build, or that live in another document, cannot be seen here.
    hidden_labels = bool(
        re.search(r"\\(?:re)?newcommand[^\n]*\\label\s*\{[^}]*#", preamble + source)
        or re.search(r"\\externaldocument|\\zexternaldocument", source)
    )
    findings: list[Finding] = []
    undefined = [key for key in references if key not in labels and key not in option_labels]
    if undefined:
        unsure = incomplete or hidden_labels
        findings.append(
            Finding(
                severity="medium" if unsure else "high",
                category=CATEGORY,
                title=(
                    "A reference points to a label that does not exist"
                    if len(undefined) == 1
                    else f"{len(undefined)} references point to labels that do not exist"
                ),
                detail="LaTeX prints \u201c??\u201d for these: "
                + ", ".join(undefined[:12])
                + (f" and {len(undefined) - 12} more" if len(undefined) > 12 else "")
                + "."
                + (
                    " The label may be defined in a file that was not uploaded."
                    if incomplete
                    else " The labels may be created by a macro, which this check cannot see."
                    if hidden_labels
                    else ""
                ),
                quotes=tuple(
                    Quote(
                        _line_text(source, references[key]), _line_location(source, references[key])
                    )
                    for key in undefined[:3]
                ),
                suggestion="Add the missing \\label, or correct the key in the reference.",
                confidence="medium" if unsure else "high",
            )
        )

    duplicates = [key for key, count in labels.items() if count > 1]
    if duplicates:
        first = {
            key: re.search(rf"\\label\s*(?:\[[^\]]*\])?\s*\{{{re.escape(key)}\}}", source)
            for key in duplicates
        }
        findings.append(
            Finding(
                severity="high",
                category=CATEGORY,
                title=(
                    "A label is defined twice"
                    if len(duplicates) == 1
                    else f"{len(duplicates)} labels are defined twice"
                ),
                detail="References to a label defined twice point to the last definition: "
                + ", ".join(duplicates[:12])
                + ".",
                quotes=tuple(
                    Quote(_line_text(source, match.start()), _line_location(source, match.start()))
                    for match in first.values()
                    if match
                )[:3],
                suggestion="Give each figure, table, equation and section its own label.",
            )
        )

    used_anywhere = set(references)
    for match in _ANY_ARGUMENT_RE.finditer(source):
        if not match.group(0).startswith("\\label"):
            used_anywhere.update(part.strip() for part in match.group(1).split(","))
    floats = list(_FLOAT_RE.finditer(source))
    unreferenced = []
    for env in floats:
        keys = [key.strip() for key in _LABEL_RE.findall(env.group("body"))]
        if keys and not any(key in used_anywhere for key in keys):
            unreferenced.append((env, keys[0]))
    if unreferenced and not incomplete:
        findings.append(
            Finding(
                severity="medium",
                category=CATEGORY,
                title=(
                    f"{len(unreferenced)} figures or tables are"
                    if len(unreferenced) > 1
                    else "A figure or table is"
                )
                + " never referred to in the text",
                detail="No \\ref or similar command points to: "
                + ", ".join(key for _env, key in unreferenced[:12])
                + ".",
                quotes=tuple(
                    Quote(_line_text(source, env.start()), _line_location(source, env.start()))
                    for env, _key in unreferenced[:3]
                ),
                suggestion="Refer to every figure and table in the text; most journals require it.",
                confidence="medium",
            )
        )

    figure_count = sum(
        env.group("env").rstrip("*") in ("figure", "wrapfigure", "sidewaysfigure", "SCfigure")
        for env in floats
    )
    table_count = sum(
        env.group("env").rstrip("*") in ("table", "wraptable", "sidewaystable", "longtable")
        for env in floats
    )
    body = source[begin:] if begin != -1 else source
    offset = begin if begin != -1 else 0
    reported = set()
    for match in _HARD_CODED_RE.finditer(body):
        kind = "table" if match.group("kind") == "Table" else "figure"
        count = table_count if kind == "table" else figure_count
        number = int(match.group("number"))
        if incomplete or count == 0 or number <= count or (kind, number) in reported:
            continue
        if _is_foreign(body, match.start(), match.end()):
            continue
        reported.add((kind, number))
        findings.append(
            Finding(
                severity="medium",
                category=CATEGORY,
                title=f"{match.group('kind')} {number} is referred to, but the source has "
                f"{count} {kind}{'s' if count != 1 else ''}",
                detail="The number is typed rather than produced by \\ref, and no "
                f"{kind} with this number exists in the file.",
                quotes=(
                    Quote(
                        _line_text(body, match.start()),
                        _line_location(source, offset + match.start()),
                    ),
                ),
                suggestion=f"Use \\ref with the {kind}'s label so that the number stays right.",
                confidence="medium",
            )
        )
    return findings
