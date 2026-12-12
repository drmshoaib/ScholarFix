"""BibTeX parsing and reconciliation of citation keys against a bibliography.

The parser is deliberately small and dependency-free. It reads entry types,
keys and fields from ``.bib`` text, which is enough to answer the questions an
author asks before submission: which cited keys are missing, which keys are
duplicated, and which cited entries lack basic fields.
"""

from __future__ import annotations

import bisect
import difflib
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache

_ENTRY_START_RE = re.compile(r"@([A-Za-z]+)\s*([{(])")
_FIELD_NAME_RE = re.compile(r"\s*,?\s*([A-Za-z][\w:\-]*)\s*=\s*")
_BARE_VALUE_RE = re.compile(r"[^\s,#{}\"]+")
_CONCAT_RE = re.compile(r"\s*#\s*")
_NON_ENTRY_TYPES = {"comment", "string", "preamble"}
_NEXT_ENTRY_RE = re.compile(r"\n[ \t]*@")
# Braces, the closing parenthesis of an @type(...) entry, and escaped characters.
_DELIMITER_RE = re.compile(r"\\.|[{})]", flags=re.DOTALL)
_BRACE_RE = re.compile(r"\\.|[{}]", flags=re.DOTALL)

# A command is found first and its arguments read only if its name contains "cite", so the
# name is never backtracked over (SEC-1). Optional arguments are read up to 500 characters.
_COMMAND_RE = re.compile(r"\\([A-Za-z]+)")
_CITE_ARGUMENTS_RE = re.compile(r"\*?(?:\s*\[[^\]]{0,500}+\])*+\s*\{(?P<keys>[^{}]*)\}")
_NON_CITING_COMMANDS = {"citestyle", "setcitestyle", "defcitealias", "bibcite"}
_BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]{0,500}+\])?\s*\{([^{}]+)\}")
_BIB_RESOURCE_RE = re.compile(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}")

# Fields every cited entry should carry, plus one venue field for common types.
_TITLE_ONLY_TYPES = {"misc", "online", "software", "unpublished", "manual", "dataset"}
_VENUE_FIELDS = {
    "article": ("journal", "journaltitle"),
    "inproceedings": ("booktitle",),
    "incollection": ("booktitle",),
    "conference": ("booktitle",),
}


@dataclass(frozen=True)
class BibEntry:
    """One parsed BibTeX entry."""

    key: str
    entry_type: str
    fields: dict[str, str] = field(default_factory=dict)

    @property
    def year(self) -> str | None:
        """Four-digit year from the ``year`` or ``date`` field."""
        match = re.search(r"\d{4}", self.fields.get("year") or self.fields.get("date") or "")
        return match.group() if match else None

    @property
    def surnames(self) -> list[str]:
        """Lower-case surnames from the ``author`` field, or ``editor`` if absent.

        LaTeX accents are decoded (``M{\\"u}ller`` gives ``müller``).
        """
        return list(_surnames(self.fields.get("author") or self.fields.get("editor") or ""))

    def missing_fields(self) -> list[str]:
        """Basic fields this entry lacks."""
        if "crossref" in self.fields or "xdata" in self.fields:
            return []
        missing = []
        if "title" not in self.fields:
            missing.append("title")
        if self.entry_type in _TITLE_ONLY_TYPES:
            return missing
        if not ("author" in self.fields or "editor" in self.fields):
            missing.append("author")
        if not ("year" in self.fields or "date" in self.fields):
            missing.append("year")
        venue = _VENUE_FIELDS.get(self.entry_type)
        if venue and not any(name in self.fields for name in venue):
            missing.append(venue[0])
        return missing


@dataclass
class BibMatchReport:
    """Result of reconciling cited keys with a bibliography."""

    cited: Counter[str]
    entries: list[BibEntry]
    missing: list[str]
    unused: list[str]
    duplicates: list[str]
    suggestions: dict[str, str]
    incomplete: dict[str, list[str]]

    def summary(self) -> list[str]:
        """Neutral facts about the bibliography."""
        count = len({entry.key for entry in self.entries})
        lines = [f"BibTeX file: {count} {'entry' if count == 1 else 'entries'}."]
        if self.unused:
            lines.append(
                f"BibTeX entries never cited ({len(self.unused)}): {_join_capped(self.unused)}."
            )
        return lines

    def typed_issues(self) -> list[tuple[str, str]]:
        """Problems the author should fix, as ``(kind, message)`` pairs."""
        lines = []
        if self.missing:
            described = [
                f"{key} (did you mean {self.suggestions[key]}?)" if key in self.suggestions else key
                for key in self.missing
            ]
            lines.append(
                ("missing", f"Cited but not in the BibTeX file: {_join_capped(described)}.")
            )
        if self.duplicates:
            lines.append(("duplicate", f"Duplicate BibTeX keys: {_join_capped(self.duplicates)}."))
        if self.incomplete:
            described = [
                f"{key} ({', '.join(fields)})" for key, fields in sorted(self.incomplete.items())
            ]
            lines.append(
                ("incomplete", f"Cited entries with missing fields: {_join_capped(described)}.")
            )
        return lines

    def issues(self) -> list[str]:
        """Problems the author should fix."""
        return [message for _, message in self.typed_issues()]


def _join_capped(items: Iterable[str], limit: int = 15) -> str:
    """Join items with commas, summarising any beyond ``limit``."""
    items = list(items)
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" and {len(items) - limit} more"


def _plain(value: str) -> str:
    """Remove LaTeX markup from a field value."""
    value = re.sub(r"\\[A-Za-z]+\s*", "", value)
    return re.sub(r"[{}\\'\"`^~]", "", value).strip()


def latex_to_unicode(value: str) -> str:
    """Decode LaTeX accents and drop markup: ``{\\'O} Briain`` gives ``Ó Briain``."""
    if "\\" not in value:
        return value.replace("{", "").replace("}", "").strip()
    try:
        from pylatexenc.latex2text import LatexNodes2Text

        return " ".join(LatexNodes2Text().latex_to_text(value).split())
    except Exception:  # malformed markup: fall back to stripping it
        return _plain(value)


def fold_name(name: str) -> str:
    """Lower-case a name and remove accents, so that Müller matches Muller."""
    name = unicodedata.normalize("NFKD", name.replace("ß", "ss").replace("ø", "o"))
    name = name.replace("Ø", "O").replace("ł", "l").replace("Ł", "L")
    return "".join(char for char in name if not unicodedata.combining(char)).lower().strip()


@lru_cache(maxsize=4096)
def _surnames(names: str) -> tuple[str, ...]:
    surnames = []
    for name in re.split(r"\s+and\s+", names):
        name = latex_to_unicode(name)
        if not name or name.lower() == "others":
            continue
        surname = name.split(",")[0] if "," in name else name.split()[-1]
        surnames.append(surname.strip().lower())
    return tuple(surnames)


def _closing_index(text: str, start: int, end: int | None = None) -> int:
    """Return the index closing the delimiter at ``start``, or -1 if unbalanced.

    Only ``text[start:end]`` is searched. A backslash escapes the character after it.
    """
    closer = "}" if text[start] == "{" else ")"
    depth = 0
    for match in _DELIMITER_RE.finditer(text, start, len(text) if end is None else end):
        char = match.group()
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and closer == "}":
                return match.start()
        elif char == ")" and closer == ")" and depth == 0:
            return match.start()
    return -1


def _parse_fields(body: str) -> dict[str, str]:
    """Parse ``name = value`` pairs from the body of an entry."""
    fields: dict[str, str] = {}
    index = 0
    while True:
        name_match = _FIELD_NAME_RE.match(body, index)
        if not name_match:
            break
        name = name_match.group(1).lower()
        index = name_match.end()
        parts = []
        while index < len(body):
            char = body[index]
            if char == "{":
                end = _closing_index(body, index)
                if end == -1:
                    end = len(body)
                parts.append(body[index + 1 : end])
                index = end + 1
            elif char == '"':
                end = index + 1
                depth = 0
                while end < len(body) and not (body[end] == '"' and depth == 0):
                    depth += {"{": 1, "}": -1}.get(body[end], 0)
                    end += 1
                parts.append(body[index + 1 : end])
                index = end + 1
            else:
                bare = _BARE_VALUE_RE.match(body, index)
                if not bare:
                    break
                parts.append(bare.group())
                index = bare.end()
            concat = _CONCAT_RE.match(body, index)
            if not concat:
                break
            index = concat.end()
        fields.setdefault(name, " ".join("".join(parts).split()))
    return fields


def _brace_partners(text: str) -> dict[int, int]:
    """The closing brace of every balanced ``{``, by position, found in one pass.

    Gives the same answer as ``_closing_index`` for a brace that is not itself escaped.
    """
    partners: dict[int, int] = {}
    stack: list[int] = []
    for match in _BRACE_RE.finditer(text):
        if match.group() == "{":
            stack.append(match.start())
        elif match.group() == "}" and stack:
            partners[stack.pop()] = match.start()
    return partners


def parse_bibtex(text: str) -> list[BibEntry]:
    """Parse BibTeX text into entries, keeping duplicates in file order.

    An entry whose braces do not close stops at the next line that starts with "@", so the
    rest of the file is not lost. Closing braces are found in one pass over the file, so an
    unbalanced entry does not cost a scan of the rest of it (SEC-1).
    """
    text = re.sub(r"(?m)^[ \t]*%.*$", "", text)
    partners = _brace_partners(text)
    line_starts = [match.start() for match in _NEXT_ENTRY_RE.finditer(text)]
    entries = []
    position = 0
    while True:
        start = _ENTRY_START_RE.search(text, position)
        if not start:
            break
        open_index = start.end() - 1
        following = bisect.bisect_left(line_starts, open_index)
        limit = line_starts[following] if following < len(line_starts) else len(text)
        if text[open_index] == "{":
            close_index = partners.get(open_index, -1)
        else:  # @type(...): rare, so searched only as far as the next entry
            close_index = _closing_index(text, open_index, limit)
        if close_index == -1:
            close_index = limit
        position = close_index + 1

        entry_type = start.group(1).lower()
        if entry_type in _NON_ENTRY_TYPES:
            continue
        key, _, body = text[open_index + 1 : close_index].partition(",")
        key = key.strip()
        if key:
            entries.append(BibEntry(key=key, entry_type=entry_type, fields=_parse_fields(body)))
    return entries


def strip_latex_comments(source: str) -> str:
    """Remove ``%`` comments from LaTeX source."""
    return re.sub(r"(?<!\\)%.*", "", source)


def extract_cite_keys(source: str) -> Counter[str]:
    """Count the keys cited by ``\\cite``-family commands in LaTeX source.

    Covers natbib and biblatex forms such as ``\\citep``, ``\\textcite`` and
    ``\\autocite``, with optional arguments and several keys per command.
    ``\\nocite{*}`` is recorded under the key ``*``.
    """
    keys: Counter[str] = Counter()
    source = strip_latex_comments(source)
    position = 0
    while command := _COMMAND_RE.search(source, position):
        position = command.end()
        name = command.group(1)
        if "cite" not in name:
            continue
        arguments = _CITE_ARGUMENTS_RE.match(source, position)
        if not arguments:
            continue
        position = arguments.end()
        if name.lower() in _NON_CITING_COMMANDS:
            continue
        for key in arguments.group("keys").split(","):
            if key.strip():
                keys[key.strip()] += 1
    return keys


def extract_bibitem_keys(source: str) -> list[str]:
    """Keys defined by ``\\bibitem`` in a ``thebibliography`` environment."""
    return [key.strip() for key in _BIBITEM_RE.findall(strip_latex_comments(source))]


def extract_bib_resources(source: str) -> list[str]:
    """Names of the ``.bib`` files a LaTeX source loads."""
    names = []
    for group in _BIB_RESOURCE_RE.findall(strip_latex_comments(source)):
        for name in group.split(","):
            name = name.strip()
            if name:
                names.append(name if name.endswith(".bib") else f"{name}.bib")
    return names


def match_keys(
    cited: Iterable[str], defined: Iterable[str]
) -> tuple[list[str], list[str], dict[str, str]]:
    """Compare cited keys with defined keys.

    Returns ``(missing, unused, suggestions)``: cited keys with no definition,
    defined keys never cited, and the closest defined key for each missing one.
    """
    cited_keys = list(dict.fromkeys(cited))
    defined_keys = list(dict.fromkeys(defined))
    cites_everything = "*" in cited_keys
    cited_set = set(cited_keys) - {"*"}
    defined_set = set(defined_keys)

    missing = [key for key in cited_keys if key != "*" and key not in defined_set]
    unused = [] if cites_everything else [key for key in defined_keys if key not in cited_set]

    by_lower = {key.lower(): key for key in defined_keys}
    suggestions = {}
    for key in missing:
        if key.lower() in by_lower:
            suggestions[key] = by_lower[key.lower()]
            continue
        close = difflib.get_close_matches(key, defined_keys, n=1, cutoff=0.8)
        if close:
            suggestions[key] = close[0]
    return missing, unused, suggestions


def match_bibliography(cited: Counter[str], bib_text: str) -> BibMatchReport:
    """Reconcile cited keys with the entries of a ``.bib`` file."""
    entries = parse_bibtex(bib_text)
    key_counts = Counter(entry.key for entry in entries)
    missing, unused, suggestions = match_keys(cited, key_counts)

    by_key: dict[str, BibEntry] = {}
    for entry in entries:
        by_key.setdefault(entry.key, entry)
    cites_everything = "*" in cited
    incomplete = {
        key: entry.missing_fields()
        for key, entry in by_key.items()
        if (cites_everything or key in cited) and entry.missing_fields()
    }

    return BibMatchReport(
        cited=cited,
        entries=entries,
        missing=missing,
        unused=unused,
        duplicates=[key for key, count in key_counts.items() if count > 1],
        suggestions=suggestions,
        incomplete=incomplete,
    )


def find_entry(entries: Iterable[BibEntry], surname: str, year: str) -> BibEntry | None:
    """Find the entry whose first author and year match an author-year citation.

    Names are compared without accents or case. A name with a particle
    ("van Dijk") also matches on its last word, because entries differ in
    where they put the particle.
    """
    wanted = fold_name(surname)
    wanted_last = wanted.split()[-1] if wanted else ""
    year = year[:4]
    fallback = None
    for entry in entries:
        if entry.year != year:
            continue
        names = [fold_name(name) for name in entry.surnames]
        matches = [
            name == wanted or (name.split() or [""])[-1] == wanted_last for name in names
        ]
        if not any(matches):
            continue
        if matches[0]:
            return entry
        fallback = fallback or entry
    return fallback
