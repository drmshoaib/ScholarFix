"""Rewrite a section passage by passage.

A section is cut into passages (paragraphs, or groups of sentences when a
paragraph is long), each passage is rewritten on its own, and the results come
back aligned with the originals. That alignment is what lets the author accept
or keep each paragraph and lets the export show tracked changes.

Every rewrite is checked before it is used: citations, labels, cross-references,
numbers with their units, mathematics, URLs and DOIs must come through unchanged,
nothing of the kind may be added, the length must stay within bounds, and the text
must not carry remarks from the model. A rewrite that fails is requested once more
with a stricter reminder; if that fails too, the paragraph is kept as written,
marked as not rewritten with a short reason, and not charged.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from config import OPENAI_MODEL
from feedback.ai_suggestions import (
    REQUEST,
    RETRY_REMINDER,
    SERVICE,
    UNAVAILABLE,
    RewriteError,
    build_messages,
    estimate_cost_micro_usd,
    get_client,
    output_token_budget,
    request_rewrite,
)
from utils.text_metrics import split_paragraphs, split_sentences

PASSAGE_MAX_CHARS = 1500
# A passage longer than this (a long LaTeX block, say) is not sent at all, rather than cut.
PASSAGE_SEND_MAX_CHARS = PASSAGE_MAX_CHARS * 4
MIN_PROSE_WORDS = 8
# Fewest characters one charged word may stand for. Prose averages about six characters a
# word, space included, so it is charged by its words; text with few spaces (words joined by
# commas, long formulas) is charged by its length instead (SEC-6).
CHARS_PER_CHARGED_WORD = 10
# Validation retries: one stricter request after a rejected rewrite.
VALIDATION_RETRIES = 1

LATEX_INSTRUCTION = (
    "The text is LaTeX source. Keep every command, environment, mathematical expression, "
    "citation key, label and cross-reference exactly as written, and change only the prose."
)

_LATEX_NON_PROSE_RE = re.compile(
    r"^\s*\\begin\{(?:equation|align|gather|multline|eqnarray|figure|table|tabular|"
    r"thebibliography|lstlisting|verbatim|tikzpicture|algorithm)\*?\}"
)
# Mathematics in \[...\] or \(...\) ends at the first closer, and an opener inside it ends the
# attempt, so an unclosed opener costs a scan to the next delimiter only. Optional arguments
# are read up to 500 characters. Both keep planning linear on hostile source (SEC-1).
_LATEX_MARKUP_RE = re.compile(
    r"\$[^$]*\$"
    r"|\\\[(?:[^\\]|\\(?![\[\]]))*+\\\]"
    r"|\\\((?:[^\\]|\\(?![()]))*+\\\)"
    r"|(?<!\\)%.*"
    r"|\\[A-Za-z@]++\*?(?:\[[^\]]{0,500}+\])*+",
    flags=re.DOTALL,
)
_PROSE_WORD_RE = re.compile(r"[A-Za-z]{2,}")
# Where Word text had an equation (parsers.docx_parser.EQUATION_PLACEHOLDER). A rewrite keeps
# every marker, and a paragraph of nothing but markers (a displayed equation, perhaps with its
# number) is kept as a passage that is not rewritten, so the export shows where it was.
EQUATION_MARKER = "[equation]"
_EQUATION_LINE_RE = re.compile(
    r"^[ \t]*\[equation\](?:[ \t]*\[equation\])*[ \t]*(?:\(\s*[\w.]{1,10}\s*\)[ \t]*)?$",
    flags=re.MULTILINE,
)

# Why a passage was not rewritten, in words an author can read. Keys are ``RewriteItem.failure``.
REASONS = {
    UNAVAILABLE: "rewriting is temporarily unavailable",
    SERVICE: "the rewriting service did not respond",
    REQUEST: "the rewriting service could not process it",
    "stopped": "not sent, because the rewriting service stopped responding",
    "too_long": "too long to rewrite in one piece",
    "unexpected": "something went wrong on our side",
    "empty": "the rewriting service returned nothing usable",
    "truncated": "the rewrite was cut short",
    "artefact": "the rewrite included a remark from the AI service",
    "citation": "would have changed a citation",
    "reference": "would have changed a label or cross-reference",
    "number": "would have changed a number or unit",
    "maths": "would have changed an equation or symbol",
    "link": "would have changed a URL or DOI",
    "latex": "would have changed the LaTeX markup",
    "length": "would have changed the length too much",
}

# What the stricter reminder tells the model about a rejected rewrite.
_PROBLEMS = {
    "empty": "was empty",
    "truncated": "was cut short",
    "artefact": "contained an introduction, a note or a marker that is not part of the passage",
    "citation": "changed, removed or added a citation",
    "reference": "changed, removed or added a label or cross-reference",
    "number": "changed, removed or added a number or unit, or changed a minus sign, a "
    "comparison such as < or >, or the order of the numbers",
    "maths": "changed, removed or added a mathematical expression or symbol",
    "link": "changed, removed or added a URL or DOI",
    "latex": "changed, removed or added a LaTeX command or comment",
    "length": "was much longer or shorter than the passage",
}


class InsufficientCredit(RewriteError):
    """Raised before any request when the allowance does not cover the passages."""

    def __init__(self, needed: int, available: int) -> None:
        super().__init__(f"{needed} words needed, {available} available.", "credit")
        self.needed = needed
        self.available = available


@dataclass
class RewriteItem:
    """One passage and its suggested rewrite.

    ``rewrite`` equals ``original`` when the passage was not sent (too short, or
    not prose) or when no usable rewrite came back. In the second case
    ``failure`` names the cause, ``reason`` explains it to the author, and
    ``error`` holds detail for developers; none of them contains manuscript text.
    ``words_charged`` is set only for a rewrite that passed validation and changed the
    passage; one that came back unchanged is not charged.
    """

    original: str
    rewrite: str
    error: str = ""
    failure: str = ""
    words_charged: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0

    @property
    def changed(self) -> bool:
        """Whether the rewrite differs from the original in more than spacing."""
        return self.rewrite.split() != self.original.split()

    @property
    def reason(self) -> str:
        """Why the passage was not rewritten, or an empty string."""
        if not self.failure:
            return ""
        return REASONS.get(self.failure, REASONS[REQUEST])


@dataclass(frozen=True)
class RewriteUsage:
    """What one rewrite used, for metering and cost accounting."""

    model: str
    words_charged: int
    input_tokens: int
    output_tokens: int
    cost_micro_usd: int
    requests: int
    passages_rewritten: int
    passages_failed: int
    passages_unchanged: int = 0  # sent, passed the checks, came back unchanged; not charged


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def _prose_word_count(text: str, latex: bool) -> int:
    if latex:
        text = _LATEX_MARKUP_RE.sub(" ", text)
    return len(_PROSE_WORD_RE.findall(text.replace(EQUATION_MARKER, " ")))


def plan_passages(text: str, max_chars: int = PASSAGE_MAX_CHARS) -> list[tuple[str, bool]]:
    """Cut plain text into ``(passage, rewritable)`` pairs.

    Paragraphs longer than ``max_chars`` are divided at sentence boundaries.
    Passages with too few words to be prose are marked as not rewritable, and so is a line
    holding only ``[equation]`` markers (a displayed equation in Word text), which is kept in
    its place.
    """
    passages: list[tuple[str, bool]] = []
    start = 0
    for equation in _EQUATION_LINE_RE.finditer(text):
        passages += _plan_prose(text[start : equation.start()], max_chars)
        passages.append((" ".join(equation.group().split()), False))
        start = equation.end()
    return passages + _plan_prose(text[start:], max_chars)


def _plan_prose(text: str, max_chars: int) -> list[tuple[str, bool]]:
    passages = []
    for paragraph in split_paragraphs(text):
        if len(paragraph) <= max_chars:
            passages.append(paragraph)
            continue
        current = ""
        for sentence in split_sentences(paragraph) or [paragraph]:
            if current and len(current) + len(sentence) + 1 > max_chars:
                passages.append(current)
                current = sentence
            else:
                current = f"{current} {sentence}".strip()
        if current:
            passages.append(current)
    return [(passage, _prose_word_count(passage, False) >= MIN_PROSE_WORDS) for passage in passages]


def plan_latex_passages(source: str) -> list[tuple[str, bool]]:
    """Cut LaTeX source into ``(passage, rewritable)`` pairs at blank lines.

    Equations, figures, tables and other non-prose blocks are kept but marked
    as not rewritable, so they pass through untouched.
    """
    passages = []
    for block in re.split(r"\n[ \t]*\n", source):
        if not block.strip():
            continue
        rewritable = (
            not _LATEX_NON_PROSE_RE.match(block)
            and _prose_word_count(block, True) >= MIN_PROSE_WORDS
        )
        passages.append((block.strip("\n"), rewritable))
    return passages


def words_to_charge(text: str) -> int:
    """Words of allowance a rewrite of ``text`` uses: its words, or one per 10 characters.

    The larger of the two counts, so that text with few spaces still pays for its length.
    """
    return max(len(text.split()), -(-len(text) // CHARS_PER_CHARGED_WORD))


def limit_passages(
    passages: list[tuple[str, bool]], max_chars: int, max_words: int | None = None
) -> tuple[list[tuple[str, bool]], bool]:
    """Keep leading passages within ``max_chars``, and within ``max_words`` charged words.

    Returns the kept list and whether it was cut. The first passage is always kept.
    """
    kept = []
    total_chars = total_words = 0
    for passage, rewritable in passages:
        words = words_to_charge(passage) if rewritable else 0
        over_chars = total_chars + len(passage) > max_chars
        over_words = max_words is not None and total_words + words > max_words
        if kept and (over_chars or over_words):
            return kept, True
        kept.append((passage, rewritable))
        total_chars += len(passage)
        total_words += words
    return kept, False


def words_needed(passages: list[tuple[str, bool]]) -> int:
    """Words that would be charged if every rewritable passage were rewritten."""
    return sum(words_to_charge(text) for text, rewritable in passages if rewritable)


# ---------------------------------------------------------------------------
# Spelling
# ---------------------------------------------------------------------------

_OUR_WORDS = (
    r"colou?r(?:s|ed|ing|ful|less)?|behaviou?r(?:s|al|ally)?|favou?r(?:s|ed|ing|able|ably|ite)?"
    r"|honou?r(?:s|ed|ing|able)?|labou?r(?:s|ed|ing|er|ers)?|neighbou?r(?:s|ing|hood)?"
    r"|vapou?rs?|flavou?r(?:s|ed)?|endeavou?r(?:s|ed|ing)?|odou?rs?|tumou?rs?|rigou?r|vigou?r"
    r"|humou?r|rumou?rs?"
)
_BRITISH_RE = re.compile(
    r"\b(?:(?:centre|fibre|theatre|calibre|litre)(?:s|d)?|(?:centi|milli|kilo|micro|nano)?metres?"
    r"|(?:analys|paralys|catalys|hydrolys)(?:e|ed|ing)"
    r"|(?:model|label|travel|signal|cancel|fuel|level|channel|tunnel|total)l(?:ed|ing|er|ers)"
    r"|(?:organ|recogn|real|optim|minim|maxim|normal|character|general|parameter|summar|util"
    r"|standard|visual|stabil|initial|categor|priorit|emphas|synthes|hypothes|special|local"
    r"|polar|random|regular|memor|theor)is(?:e|es|ed|ing|ation|ations)"
    r"|defence|offence|licence|aluminium|programmes?|catalogue"
    r"|(?:haem|anaem|paed|oesoph|oestr|aetiol|leukaem|ischaem|gynaecol)\w*)\b",
    flags=re.IGNORECASE,
)
_AMERICAN_RE = re.compile(
    r"\b(?:(?:center|fiber|theater|caliber|liter)(?:s|ed)?|(?:centi|milli|kilo|micro|nano)meters?"
    r"|(?:analyz|paralyz|catalyz|hydrolyz)(?:e|ed|es|ing)"
    r"|(?:model|label|travel|signal|cancel|fuel|level|channel|tunnel|total)(?:ed|ing|er|ers)"
    r"|defense|offense|aluminum"
    r"|(?:hemoglobin|anemi|pediatric|esophag|estrogen|etiolog|leukemi|ischemi|gynecolog)\w*)\b",
    flags=re.IGNORECASE,
)
_OUR_RE = re.compile(rf"\b(?:{_OUR_WORDS})\b", flags=re.IGNORECASE)


def detect_spelling(text: str) -> str:
    """Return ``"British"``, ``"American"`` or ``""`` when the text gives no clear sign.

    Counts spellings that differ between the two. ``-ize`` endings are not counted as
    American, because Oxford spelling uses them with otherwise British spelling.
    """
    british = len(_BRITISH_RE.findall(text))
    american = len(_AMERICAN_RE.findall(text))
    for word in _OUR_RE.findall(text):
        if "our" in word.lower():
            british += 1
        else:
            american += 1
    if british > american:
        return "British"
    if american > british:
        return "American"
    return ""


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

_YEAR = r"(?:1[6-9]|20)\d\d[a-z]?"
_SURNAME = r"[A-Z\u00C0-\u00DE][\w'\u2019\-]+"
_AUTHORS = rf"{_SURNAME}(?:\s+et\s+al\.?|\s+(?:and|&)\s+{_SURNAME})?"
_NOT_AUTHORS = {
    "In", "From", "Since", "By", "During", "Until", "Before", "After", "The", "For", "And",
    "See", "Also", "Between", "Of", "On", "At", "Up", "To", "As", "Around", "About", "Circa",
}

_CITE_COMMAND_RE = re.compile(
    r"\\[A-Za-z]*[cC]ite[A-Za-z]*\*?(?:\s*\[[^\]]*\]){0,2}\s*\{[^}]*\}"
)
_REF_COMMAND_RE = re.compile(
    r"\\(?:[cC]?ref|eqref|autoref|pageref|nameref|vref|subref|cpageref)\*?\{[^}]*\}"
)
_LABEL_COMMAND_RE = re.compile(r"\\label\{[^}]*\}")
_NUMBERED_CITATION_RE = re.compile(r"\[\s*\d+(?:\s*[-\u2013\u2014,;]\s*\d+)*\s*\]")
_PAREN_GROUP_RE = re.compile(r"\(([^()]*)\)")
_PAREN_CITATION_RE = re.compile(rf"({_AUTHORS})\s*,?\s+({_YEAR}(?:\s*,\s*{_YEAR})*)")
_NARRATIVE_CITATION_RE = re.compile(rf"({_AUTHORS})\s+\(({_YEAR}(?:\s*[,;]\s*{_YEAR})*)\)")
_URL_COMMAND_RE = re.compile(r"\\(?:url|href)\{([^}]*)\}")
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"{}\\]+", flags=re.IGNORECASE)
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s<>\"{}\\]+")
_TRAILING_PUNCTUATION = ".,;:)]}'\u2019\""
_DISPLAY_MATH_RE = re.compile(
    r"\\begin\{(equation|align|gather|multline|eqnarray|math|displaymath|split)(\*?)\}"
    r".*?\\end\{\1\2\}|\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)",
    flags=re.DOTALL,
)
_INLINE_MATH_RE = re.compile(r"(?<!\\)\$(?:\\.|[^$\\])+\$", flags=re.DOTALL)
_LATEX_COMMAND_RE = re.compile(r"\\([A-Za-z]+)")
_LATEX_COMMENT_RE = re.compile(r"(?<!\\)%(.*)$", flags=re.MULTILINE)
# Greek letters, arrows, mathematical operators and symbols, super- and subscripts.
_MATH_SYMBOL_RE = re.compile(
    "[\u0391-\u03a9\u03b1-\u03c9\u03d1\u03d5\u03f5\u00b1\u00d7\u00f7\u00b2\u00b3\u00b9"
    "\u2070-\u209f\u2190-\u21ff\u2200-\u22ff\u27e8\u27e9\u2102-\u214f<>=]"
)
_UNIT = (
    r"%|\u2030|\u00b0\s?[CFK]?|(?:[kMGTmµμnp]|\u00b5)?(?:m|g|s|Hz|W|J|N|Pa|V|A|L|l|mol|M|eV|Wh|Gy"
    r"|Sv|Bq|K|B|bit)(?:\^?-?[0-9])?|min|h|hr|yr|d|cm|mm|km|kg|mg|ml|mL|dB|ppm|ppb|rpm|bp|kb|Mb"
)
# A comparison written before a number belongs to it, so "p < 0.05" cannot become "p > 0.05".
_COMPARISON = "<=|>=|[<>=±≈≠≤≥≦≧≪≫⩽⩾]"
# Numbers such as 5, -0.6, 0.05, .05 (APA style), 1,284 and 2.1, each with its sign, any
# comparison before it and any unit after it. A minus sign is a hyphen-minus or U+2212 that
# does not follow a letter, digit, bracket or another dash (so 10-20 and 10--20 are ranges),
# or an en dash after a space or an opening bracket (some authors type it as a minus).
_NUMBER_RE = re.compile(
    rf"(?:(?P<op>{_COMPARISON})[ \t   ]*)?"
    r"(?P<sign>(?<![\w.)\]\-−–])[-−]|(?<=[\s(\[{])–)?"
    r"(?<![\w.])(?P<value>\.\d+|\d+(?:[.,]\d+)*)"
    rf"(?:\s?(?P<unit>(?:{_UNIT})(?:/[A-Za-zµμ]+)?)(?![A-Za-z]))?"
)
_THOUSANDS_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_COMPARISON_FORMS = {"<=": "≤", ">=": "≥", "≦": "≤", "≧": "≥",
                     "⩽": "≤", "⩾": "≥"}


def _numbers_by_unit(text: str) -> dict[str, list[str]]:
    """The numbers in ``text``, grouped by unit, each group in order of appearance.

    Each number is kept with its comparison, sign and unit, in one written form: every minus
    sign becomes a hyphen-minus, thousands separators go (1,000 and 1000), a bare decimal gains
    its leading zero (.05 and 0.05), and so does the space before a unit. Trailing zeros are
    kept, because 0.50 and 0.5 state different precision.

    Two passages agree when every group is the same list. A dropped repeat, a changed sign or
    comparison, and two values of one unit swapped (12 m3/s in winter and 31 m3/s in summer)
    all change a group. A number may still move past one of another unit, as when "5 m/s in
    2020" becomes "In 2020 ... 5 m/s".
    """
    grouped: dict[str, list[str]] = {}
    for match in _NUMBER_RE.finditer(text):
        comparison = match.group("op") or ""
        value = match.group("value")
        if _THOUSANDS_RE.fullmatch(value):
            value = value.replace(",", "")
        if value.startswith("."):
            value = "0" + value
        unit = (match.group("unit") or "").replace(" ", "").replace("µ", "μ")
        sign = "-" if match.group("sign") else ""
        comparison = _COMPARISON_FORMS.get(comparison, comparison)
        grouped.setdefault(unit, []).append(f"{comparison}{sign}{value}{unit}")
    return grouped


def _without_number_signs(text: str) -> str:
    """``text`` without the minus signs that belong to numbers, which are compared there."""

    def drop_sign(match: re.Match) -> str:
        if not match.group("sign"):
            return match.group(0)
        start, end = match.start("sign") - match.start(), match.end("sign") - match.start()
        return match.group(0)[:start] + match.group(0)[end:]

    return _NUMBER_RE.sub(drop_sign, text)

_ARTEFACT_RES = [
    re.compile(r"^\W*here(?:'s|\u2019s| is| are)\b[^\n]{0,80}:", flags=re.IGNORECASE),
    re.compile(
        r"^\W*(?:sure|certainly|of course|absolutely|okay)\b\s*[!.,]\s*(?:here|below|i\b)",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"^\W*(?:the\s+)?(?:rewritten|revised|edited|improved|updated)\s+"
        r"(?:text|passage|version|paragraph)\s*:",
        flags=re.IGNORECASE,
    ),
    re.compile(
        r"\bas an? (?:ai|artificial intelligence|(?:large )?language model)\b", flags=re.IGNORECASE
    ),
    re.compile(r"\bI(?:'m| am) (?:sorry|unable)\b|\bI (?:cannot|can't|apologi[sz]e)\b"),
    re.compile(r"<<<|>>>|</?passage\b", flags=re.IGNORECASE),
    re.compile(
        r"(?:^|\n)\s*(?:notes?|changes(?: made)?|explanation|summary of changes)\s*:",
        flags=re.IGNORECASE,
    ),
    re.compile(r"```"),
]


def _clean_url(url: str) -> str:
    return url.rstrip(_TRAILING_PUNCTUATION)


def _squash(text: str) -> str:
    return " ".join(text.split())


@dataclass
class _Protected:
    """The parts of a passage a rewrite must keep, and the prose left after removing them."""

    equations: int
    citations: Counter
    references: set
    labels: Counter
    links: set
    maths: set
    symbols: set
    numbers: dict  # unit -> numbers in order of appearance; see _numbers_by_unit
    commands: set
    comments: set
    words: int


def _author_year(text: str) -> tuple[Counter, str]:
    """Author-year citations as ``author|year`` keys, and the text with them removed."""
    found: Counter = Counter()

    def keys(authors: str, years: str) -> list[str]:
        if authors in _NOT_AUTHORS:
            return []
        name = _squash(authors).replace("et al.", "et al")
        return [f"{name}|{year}" for year in re.findall(_YEAR, years)]

    def narrative(match: re.Match) -> str:
        found.update(keys(match.group(1), match.group(2)))
        return " "

    def parenthetical(match: re.Match) -> str:
        group = [
            key
            for authors, years in _PAREN_CITATION_RE.findall(match.group(1))
            for key in keys(authors, years)
        ]
        if not group:
            return match.group(0)
        found.update(group)
        return " "

    text = _NARRATIVE_CITATION_RE.sub(narrative, text)
    text = _PAREN_GROUP_RE.sub(parenthetical, text)
    return found, text


def _protected(text: str, latex: bool) -> _Protected:
    """Collect what a rewrite must keep, removing each kind before looking for the next."""
    equations = text.count(EQUATION_MARKER)
    rest = text.replace(EQUATION_MARKER, " ")
    maths: set = set()
    comments: set = set()
    if latex:
        comments = {_squash(comment) for comment in _LATEX_COMMENT_RE.findall(rest)}
        rest = _LATEX_COMMENT_RE.sub(" ", rest)
        for pattern in (_DISPLAY_MATH_RE, _INLINE_MATH_RE):
            maths |= {_squash(match.group(0)) for match in pattern.finditer(rest)}
            rest = pattern.sub(" ", rest)

    citations = Counter(_squash(match) for match in _CITE_COMMAND_RE.findall(rest))
    rest = _CITE_COMMAND_RE.sub(" ", rest)
    references = {_squash(match) for match in _REF_COMMAND_RE.findall(rest)}
    rest = _REF_COMMAND_RE.sub(" ", rest)
    labels = Counter(_LABEL_COMMAND_RE.findall(rest))
    rest = _LABEL_COMMAND_RE.sub(" ", rest)

    links = {_clean_url(url) for url in _URL_COMMAND_RE.findall(rest)}
    rest = _URL_COMMAND_RE.sub(" ", rest)
    links |= {_clean_url(url) for url in _URL_RE.findall(rest)}
    rest = _URL_RE.sub(" ", rest)
    links |= {_clean_url(doi) for doi in _DOI_RE.findall(rest)}
    rest = _DOI_RE.sub(" ", rest)

    citations.update(re.sub(r"\s+", "", match) for match in _NUMBERED_CITATION_RE.findall(rest))
    rest = _NUMBERED_CITATION_RE.sub(" ", rest)
    author_year, rest = _author_year(rest)
    citations.update(author_year)

    commands = set(_LATEX_COMMAND_RE.findall(rest))
    if latex:
        rest = rest.replace("\\%", "%").replace("~", " ").replace("\\,", " ")
    # A minus sign is compared as part of its number, so writing U+2212 for a hyphen-minus is
    # not a change of symbol; comparisons are compared both as symbols and with their number.
    symbols = set(_MATH_SYMBOL_RE.findall(_without_number_signs(rest)))
    numbers = _numbers_by_unit(rest)
    return _Protected(
        equations=equations,
        citations=citations,
        references=references,
        labels=labels,
        links=links,
        maths=maths,
        symbols=symbols,
        numbers=numbers,
        commands=commands,
        comments=comments,
        words=len(text.split()),
    )


def check_rewrite(original: str, rewrite: str, *, latex: bool = False) -> str:
    """Check a rewrite against its original. Returns ``""`` if it may be used.

    Otherwise returns the first problem found, as a key of ``REASONS``. The checks are
    deterministic: everything protected in the original must appear in the rewrite,
    unchanged, and the rewrite may add nothing of the kind.
    """
    if not rewrite.strip():
        return "empty"
    for pattern in _ARTEFACT_RES:
        if pattern.search(rewrite) and not pattern.search(original):
            return "artefact"

    before, after = _protected(original, latex), _protected(rewrite, latex)
    if before.citations != after.citations:
        return "citation"
    if before.references != after.references or before.labels != after.labels:
        return "reference"
    if (
        before.maths != after.maths
        or before.symbols != after.symbols
        or before.equations != after.equations
    ):
        return "maths"
    if before.numbers != after.numbers:
        return "number"
    if before.links != after.links:
        return "link"
    if before.commands != after.commands or before.comments != after.comments:
        return "latex"
    if not 0.5 * before.words <= after.words <= 1.5 * before.words + 10:
        return "length"
    return ""


def clean_response(text: str, original: str = "") -> str:
    """Remove wrapping the model sometimes adds: code fences and enclosing quotation marks.

    Quotation marks are kept when the original passage starts with one.
    """
    text = text.strip()
    fenced = re.fullmatch(r"```[A-Za-z]*\n(.*)\n```", text, flags=re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    for left, right in (('"', '"'), ("\u201c", "\u201d")):
        if original.lstrip().startswith(left):
            continue
        if len(text) > 1 and text.startswith(left) and text.endswith(right):
            inner = text[1:-1]
            if left not in inner and right not in inner:
                text = inner.strip()
    return text


# ---------------------------------------------------------------------------
# Rewriting
# ---------------------------------------------------------------------------


def _max_output_tokens(text: str) -> int:
    """Room for a rewrite of ``text``; see ``output_token_budget``."""
    return output_token_budget(text)


def _rewrite_one(
    text: str,
    *,
    client,
    model: str,
    temperature: float,
    tone: str,
    audience: str,
    instruction: str,
    spelling: str,
    latex: bool,
    stop: threading.Event,
) -> RewriteItem:
    """Rewrite and check one passage, with one stricter retry after a rejected rewrite."""
    item = RewriteItem(original=text, rewrite=text)
    if stop.is_set():
        item.failure, item.error = "stopped", "not sent after an earlier service failure"
        return item
    if len(text) > PASSAGE_SEND_MAX_CHARS:
        item.failure, item.error = "too_long", f"passage of {len(text)} characters not sent"
        return item

    problem = ""
    for attempt in range(1 + VALIDATION_RETRIES):
        reminder = RETRY_REMINDER.format(problem=_PROBLEMS[problem]) if attempt else ""
        messages = build_messages(
            text,
            tone=tone,
            audience=audience,
            instruction=instruction,
            spelling=spelling,
            reminder=reminder,
        )
        item.requests += 1
        try:
            completion = request_rewrite(
                messages,
                client=client,
                model=model,
                temperature=temperature,
                max_output_tokens=_max_output_tokens(text),
            )
        except RewriteError as exc:
            if exc.stops_batch:
                stop.set()
            item.failure, item.error = exc.kind, str(exc)
            return item
        item.input_tokens += completion.input_tokens
        item.output_tokens += completion.output_tokens

        candidate = clean_response(completion.text, text)
        if completion.finish_reason == "length":
            problem = "truncated"
        else:
            problem = check_rewrite(text, candidate, latex=latex)
        if not problem:
            item.rewrite = candidate
            # A passage that comes back unchanged is not charged (ACC-13).
            item.words_charged = words_to_charge(text) if item.changed else 0
            return item

    item.failure, item.error = problem, f"rewrite rejected: {problem}"
    return item


def rewrite_passages(
    passages: list[tuple[str, bool]],
    *,
    tone: str = "Neutral",
    audience: str = "specialists in the field",
    instruction: str = "",
    temperature: float = 0.4,
    model: str | None = None,
    latex: bool = False,
    client=None,
    on_progress: Callable[[int, int], None] | None = None,
    max_workers: int = 4,
    spelling: str | None = None,
    allowance: int | None = None,
) -> list[RewriteItem]:
    """Rewrite each rewritable passage and return items aligned with ``passages``.

    Each rewrite is checked by ``check_rewrite``. A passage whose request fails or
    whose rewrite is rejected keeps its original text, with ``failure`` set and
    ``words_charged`` left at zero, so one failure does not lose the rest of the
    section. After a failure that would repeat (an exhausted quota, a refused key, a
    timeout or an outage that outlasted the retries), passages not yet sent are
    not sent. ``on_progress`` is called on the calling thread with ``(done, total)``
    after each passage. ``spelling`` is detected from the passages when not given.

    Raises ``InsufficientCredit`` before any request when ``allowance`` is given and
    is smaller than ``words_needed(passages)``, and ``RewriteError`` when no client
    can be created.
    """
    items = [RewriteItem(original=text, rewrite=text) for text, _ in passages]
    todo = [index for index, (_, rewritable) in enumerate(passages) if rewritable]
    if not todo:
        return items
    if allowance is not None and words_needed(passages) > allowance:
        raise InsufficientCredit(words_needed(passages), allowance)

    own_client = client is None
    if own_client:
        try:
            client = get_client()
        except Exception as exc:
            raise RewriteError(str(exc), UNAVAILABLE) from exc

    if spelling is None:
        spelling = detect_spelling("\n\n".join(passages[index][0] for index in todo))
    full_instruction = f"{instruction} {LATEX_INSTRUCTION}".strip() if latex else instruction
    stop = threading.Event()

    def rewrite_one(index: int) -> RewriteItem:
        return _rewrite_one(
            passages[index][0],
            client=client,
            model=model or OPENAI_MODEL,
            temperature=temperature,
            tone=tone,
            audience=audience,
            instruction=full_instruction,
            spelling=spelling,
            latex=latex,
            stop=stop,
        )

    try:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {pool.submit(rewrite_one, index): index for index in todo}
            for done, future in enumerate(as_completed(futures), start=1):
                index = futures[future]
                try:
                    items[index] = future.result()
                except Exception as exc:  # a bug, not a service failure: keep the original
                    items[index].failure = "unexpected"
                    items[index].error = type(exc).__name__
                if on_progress:
                    on_progress(done, len(todo))
    finally:
        if own_client:
            client.close()
    return items


def rewrite_usage(items: list[RewriteItem], model: str | None = None) -> RewriteUsage:
    """Total words charged, tokens and estimated cost of a rewrite.

    Tokens of rejected and failed attempts count towards the cost; only validated
    rewrites that changed their passage count towards the words charged.
    """
    model = model or OPENAI_MODEL
    input_tokens = sum(item.input_tokens for item in items)
    output_tokens = sum(item.output_tokens for item in items)
    return RewriteUsage(
        model=model,
        words_charged=sum(item.words_charged for item in items),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_micro_usd=estimate_cost_micro_usd(input_tokens, output_tokens, model),
        requests=sum(item.requests for item in items),
        passages_rewritten=sum(item.words_charged > 0 for item in items),
        passages_failed=sum(bool(item.failure) for item in items),
        passages_unchanged=sum(
            item.requests > 0 and not item.failure and not item.changed for item in items
        ),
    )


def final_text(items: list[RewriteItem], accepted: list[bool]) -> str:
    """Join the section using the rewrite where accepted and the original elsewhere."""
    return "\n\n".join(
        item.rewrite if use_rewrite else item.original
        for item, use_rewrite in zip(items, accepted, strict=True)
    )
