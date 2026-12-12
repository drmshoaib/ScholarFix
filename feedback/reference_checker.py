"""Verify references against Crossref.

Each reference is looked up by DOI when it has one, and by a bibliographic
search otherwise. The result says whether a published record was found and
whether its title, year and authors agree with what the manuscript gives.

Crossref does not index every book, thesis, report or preprint, so "not
found" means "could not be confirmed", never "does not exist". Only reference
details are sent; the manuscript text is not.

Retractions come from the same Crossref records. A work's ``updated-by``
list carries retractions, withdrawals and expressions of concern, both those
the publisher deposited (``"source": "publisher"``) and those from the
Retraction Watch database (``"source": "retraction-watch"``). A retraction
notice is itself a record whose ``update-to`` list names the retracted DOI.
Some publishers also prefix the title with "RETRACTED:". All three are used.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from bibtex.bib_matcher import (
    BibEntry,
    extract_cite_keys,
    parse_bibtex,
    strip_latex_comments,
)
from feedback.citation_checker import reference_entries, split_reference_list
from feedback.findings import Finding, Quote

CROSSREF_WORKS_URL = "https://api.crossref.org/works"
DOI_HANDLE_URL = "https://doi.org/api/handles/"
MAX_REFERENCES = 50
_TIMEOUT_SECONDS = 12
_MAX_ATTEMPTS = 4

CONFIRMED = "confirmed"
DOI_MISSING = "doi_missing"
MISMATCH = "mismatch"
NOT_FOUND = "not_found"
SKIPPED = "skipped"
ERROR = "error"

Fetch = Callable[[str], tuple[int, dict | None]]

# Crossref update types that change whether a work can be relied on.
RETRACTED = ("retraction", "withdrawal", "removal")
CONCERN = ("partial_retraction", "expression_of_concern")
_UPDATE_WORDS = {
    "retraction": "retracted",
    "withdrawal": "withdrawn",
    "removal": "removed",
    "partial_retraction": "partly retracted",
    "expression_of_concern": "the subject of an expression of concern",
}
_RETRACTED_TITLE_RE = re.compile(r"^(?:RETRACTED|WITHDRAWN)(?: ARTICLE)?\s*[:.\u2014\-]\s*")
_MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)  # fmt: skip
_SEARCH_FIELDS = "DOI,title,author,issued,published,container-title,updated-by,update-to"

_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"<>{}]+")
_YEAR_RE = re.compile(r"\b(?:1[6-9]|20)\d{2}\b")
_TAG_RE = re.compile(r"<[^>]+>")
_BIBITEM_SPLIT_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}")
_NOT_INDEXED_RE = re.compile(
    r"arxiv|thesis|dissertation|technical report|tech\. rep|preprint|personal communication|"
    r"in preparation|submitted|unpublished|https?://(?!(?:dx\.)?doi\.org)",
    flags=re.IGNORECASE,
)
# Longest piece of one reference kept; a search sends at most 400 characters of it.
MAX_ENTRY_CHARS = 600
# Headings of material that can follow a reference list (SEC-21).
_BACK_MATTER_HEADING_RE = re.compile(
    r"(?:§+\s*)?(?:(?:\d{1,2}|[A-Z])(?:\.\d{1,2})*\.?\s+)?"
    r"(?:appendix|appendices|supplementary|supporting information|acknowledge?ments?"
    r"|author notes?|notes|footnotes|endnotes|author contributions?|author information"
    r"|funding|conflicts? of interest|competing interests?|declarations?|data availability"
    r"|code availability|ethics|abbreviations|figure (?:captions|legends)|tables|figures"
    r"|biograph(?:y|ies)|about the authors?)\b",
    flags=re.IGNORECASE,
)
# How an author-led entry opens: "Smith, J.", "Smith J,", "Smith JA.", "Smith and".
_ENTRY_OPENING_RE = re.compile(
    r"[A-ZÀ-Þ][\w'’\-]+(?:,\s+[A-ZÀ-Þ]|\s+[A-Z]{1,3}[,.\s]|\s+(?:and|&)\s)"
)
_NOT_INDEXED_TYPES = {
    "book", "booklet", "phdthesis", "mastersthesis", "thesis", "techreport", "report", "misc",
    "online", "manual", "unpublished", "software", "dataset", "patent",
}  # fmt: skip


class ReferenceCheckError(RuntimeError):
    """Raised when the lookup service cannot be reached."""


@dataclass(frozen=True)
class Reference:
    """One reference as the manuscript gives it."""

    label: str
    text: str
    title: str = ""
    year: str = ""
    doi: str = ""
    kind: str = ""


@dataclass(frozen=True)
class ReferenceResult:
    """Outcome of looking one reference up.

    ``retraction`` is a Crossref update type from ``RETRACTED`` or ``CONCERN``
    when the matched record has one, and ``retraction_detail`` says what was
    recorded, when and by whom.
    """

    reference: Reference
    status: str
    detail: str = ""
    matched_doi: str = ""
    retraction: str = ""
    retraction_detail: str = ""


# ---------------------------------------------------------------------------
# Collecting references from the manuscript
# ---------------------------------------------------------------------------


def _clean_doi(text: str) -> str:
    match = _DOI_RE.search(text)
    return match.group().rstrip(".,;)]") if match else ""


def _plain_latex(text: str) -> str:
    text = re.sub(r"\\[A-Za-z]+\*?|[{}]", " ", text.replace("~", " ").replace("--", "-"))
    return " ".join(text.split())


def references_from_bib(entries: list[BibEntry], cited: set[str]) -> list[Reference]:
    """References for the cited BibTeX entries, or for all entries if none are cited."""
    seen: set[str] = set()
    references = []
    for entry in entries:
        if entry.key in seen or (cited and entry.key not in cited):
            continue
        seen.add(entry.key)
        fields = entry.fields
        title = _plain_latex(fields.get("title", ""))
        venue = fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle", "")
        authors = _plain_latex(fields.get("author") or fields.get("editor", ""))
        text = ". ".join(part for part in (authors, title, _plain_latex(venue), entry.year) if part)
        references.append(
            Reference(
                label=entry.key,
                text=text,
                title=title,
                year=entry.year or "",
                doi=_clean_doi(fields.get("doi", "") or fields.get("url", "")),
                kind=entry.entry_type,
            )
        )
    return references


def references_from_bibitems(source: str) -> list[Reference]:
    """References from a ``thebibliography`` environment."""
    source = strip_latex_comments(source)
    end = source.find("\\end{thebibliography}")
    parts = _BIBITEM_SPLIT_RE.split(source if end == -1 else source[:end])
    references = []
    for key, body in zip(parts[1::2], parts[2::2], strict=False):
        text = _plain_latex(body)
        if text:
            references.append(Reference(label=key.strip(), text=text, doi=_clean_doi(body)))
    return references


def _looks_like_reference(block: str) -> bool:
    """Whether a paragraph after the first entry of an unnumbered list can be a reference.

    An entry has a year (or "n.d."), a DOI, or opens like one ("Smith, J.", "Smith and").
    A heading or a paragraph of prose does not, and ends the list.
    """
    block = block.strip()
    if _BACK_MATTER_HEADING_RE.match(block):
        return False
    return bool(
        _YEAR_RE.search(block)
        or re.search(r"\bn\.\s?d\.", block)
        or _DOI_RE.search(block)
        or _ENTRY_OPENING_RE.match(block)
    )


def references_from_text(reference_list: str) -> list[Reference]:
    """References from the plain text of a reference list.

    Numbered lists are split at their numbers. Unnumbered lists are split at
    blank lines, or failing that at lines that look like the start of an entry.

    Only reference text may be sent to Crossref (SEC-21), so what follows the list is cut off
    even when no recognised heading marks it: the last numbered entry ends at its first blank
    line, an unnumbered list ends at the first paragraph that cannot be a reference, and each
    entry is cut to ``MAX_ENTRY_CHARS``.
    """
    entries = reference_entries(reference_list)
    numbered = bool(entries) and not entries[0][0].startswith("Reference ")
    if numbered:
        label, body = entries[-1]
        entries[-1] = (label, re.split(r"\n[ \t]*\n", body.strip("\n"), maxsplit=1)[0])
    else:
        for index, (_label, body) in enumerate(entries):
            if index and not _looks_like_reference(body):
                entries = entries[:index]
                break

    references = []
    for label, body in entries:
        text = " ".join(body.split())[:MAX_ENTRY_CHARS]
        if len(text.split()) >= 4:
            references.append(Reference(label=label, text=text, doi=_clean_doi(text)))
    return references


def collect_references(check_text: str, bib_text: str = "") -> list[Reference]:
    """Gather the manuscript's references from the best available source."""
    if bib_text.strip():
        cited = set(extract_cite_keys(check_text))
        cited = set() if "*" in cited else cited
        return references_from_bib(parse_bibtex(bib_text), cited)
    if "\\bibitem" in check_text:
        return references_from_bibitems(check_text)
    _body, reference_list = split_reference_list(check_text)
    return references_from_text(reference_list) if reference_list else []


# ---------------------------------------------------------------------------
# Looking references up
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Keeping within Crossref's limits (SEC-5)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CrossrefPool:
    """Crossref's limits for one pool: requests at a time, and requests per second."""

    name: str
    concurrency: int
    lookups_per_second: float  # requests for one DOI
    searches_per_second: float  # every other request


# Crossref, "Access and authentication" (updated 16 October 2025). Requests that name a contact
# address (mailto) go to the polite pool; the others share the public pool.
PUBLIC_POOL = CrossrefPool("public", concurrency=1, lookups_per_second=5, searches_per_second=1)
POLITE_POOL = CrossrefPool("polite", concurrency=3, lookups_per_second=10, searches_per_second=3)
# Longest wait a Retry-After header is obeyed for before the lookup is given up.
MAX_BACKOFF_SECONDS = 60.0


def crossref_contact() -> str:
    """The contact address for Crossref's polite pool, from CROSSREF_MAILTO, or ``""``."""
    return os.getenv("CROSSREF_MAILTO", "").strip()


def crossref_pool() -> CrossrefPool:
    """The pool this process's requests go to."""
    return POLITE_POOL if crossref_contact() else PUBLIC_POOL


class _Pacer:
    """Process-wide pacing of requests to Crossref, shared by every session.

    ``slot`` admits as many requests at a time as the pool allows. ``wait`` spaces requests of
    one kind so that their rate stays within the pool's limit, and ``pause`` holds every
    request back after Crossref has asked for less traffic.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic, sleep=time.sleep) -> None:
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._slots = {
            pool.name: threading.BoundedSemaphore(pool.concurrency)
            for pool in (PUBLIC_POOL, POLITE_POOL)
        }
        self._next = {"lookup": 0.0, "search": 0.0}
        self._paused_until = 0.0

    def slot(self, pool: CrossrefPool) -> threading.BoundedSemaphore:
        return self._slots[pool.name]

    def wait(self, kind: str, pool: CrossrefPool) -> None:
        rate = pool.lookups_per_second if kind == "lookup" else pool.searches_per_second
        with self._lock:
            now = self._clock()
            start = max(now, self._next[kind], self._paused_until)
            self._next[kind] = start + 1.0 / rate
        if start > now:
            self._sleep(start - now)

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._paused_until = max(self._paused_until, self._clock() + seconds)


PACER = _Pacer()


def _request_kind(url: str) -> str:
    """``"lookup"`` for a request about one DOI, ``"search"`` for any other."""
    return "search" if "?" in url else "lookup"


def _retry_delay(headers, attempt: int) -> float:
    """Seconds to wait before retrying: Retry-After when Crossref sends it, else 2, 4, 8 s."""
    retry_after = (headers.get("Retry-After", "") if headers else "").strip()
    if retry_after.isdigit():
        return float(retry_after)
    return 2.0 * 2**attempt


def http_fetch(url: str) -> tuple[int, dict | None]:
    """GET a JSON document. Returns ``(status, data)``; ``data`` is ``None`` on HTTP errors.

    Requests are spaced to stay within the pool's rate (see ``PACER``). A rate-limit (429) or
    overload (503) response holds back every request in the process for the time Crossref
    asks, or 2, 4 and 8 s, and the request is retried; a wait over ``MAX_BACKOFF_SECONDS``
    is not made, and the status is returned instead.
    """
    contact = crossref_contact()
    pool = crossref_pool()
    agent = f"ScholarFix/0.1 (mailto:{contact})" if contact else "ScholarFix/0.1"
    request = urllib.request.Request(url, headers={"User-Agent": agent})
    for attempt in range(_MAX_ATTEMPTS):
        PACER.wait(_request_kind(url), pool)
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 503):
                return exc.code, None
            delay = _retry_delay(exc.headers, attempt)
            PACER.pause(min(delay, MAX_BACKOFF_SECONDS))
            if attempt == _MAX_ATTEMPTS - 1 or delay > MAX_BACKOFF_SECONDS:
                return exc.code, None
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ReferenceCheckError(str(exc)) from exc
    return 429, None


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.findall(r"[a-z0-9]+", text.lower())


def _title_score(candidate_title: str, reference: Reference) -> float:
    """How well a Crossref title agrees with the reference, from 0 to 1."""
    candidate = _tokens(candidate_title)
    if len(candidate) < 2:
        return 0.0
    if reference.title:
        return difflib.SequenceMatcher(
            a=" ".join(candidate), b=" ".join(_tokens(reference.title)), autojunk=False
        ).ratio()
    present = set(_tokens(reference.text))
    significant = [token for token in candidate if len(token) > 2] or candidate
    return sum(token in present for token in significant) / len(significant)


def _item_title(item: dict) -> str:
    """The record's title, without a "RETRACTED:" prefix (which is reported separately)."""
    titles = item.get("title") or []
    title = " ".join(_TAG_RE.sub("", titles[0]).split()) if titles else ""
    return _RETRACTED_TITLE_RE.sub("", title)


def _format_date(update: dict) -> str:
    parts = ((update.get("updated") or {}).get("date-parts") or [[]])[0]
    if len(parts) >= 3 and all(isinstance(part, int) for part in parts[:3]):
        return f"{parts[2]} {_MONTHS[parts[1] - 1]} {parts[0]}"
    if parts and isinstance(parts[0], int):
        return str(parts[0])
    return ""


def _describe_update(update: dict) -> str:
    kind = update.get("type", "")
    date = _format_date(update)
    source = "Retraction Watch" if update.get("source") == "retraction-watch" else "the publisher"
    notice = update.get("DOI", "")
    text = f"Crossref records that this work was {_UPDATE_WORDS[kind]}"
    text += f" on {date}" if date else ""
    text += f" (notice {notice}" if notice else " ("
    text += f"{'; ' if notice else ''}source: {source})."
    return text


def retraction_status(item: dict, notices: dict[str, dict] | None = None) -> tuple[str, str]:
    """The most serious retraction-type update for a Crossref record, as (type, description).

    ``notices`` maps lower-case DOIs to the ``update-to`` entry of a notice
    found alongside the record in a search. Corrections and errata are not
    reported.
    """
    updates = [
        update for update in item.get("updated-by") or [] if update.get("type") in _UPDATE_WORDS
    ]
    doi = (item.get("DOI") or "").lower()
    if not updates and notices and doi in notices:
        updates = [notices[doi]]
    if updates:
        order = list(RETRACTED + CONCERN)
        update = min(updates, key=lambda entry: order.index(entry["type"]))
        return update["type"], _describe_update(update)
    titles = item.get("title") or []
    prefix = _RETRACTED_TITLE_RE.match(titles[0]) if titles else None
    if prefix:
        kind = "withdrawal" if prefix.group().startswith("WITHDRAWN") else "retraction"
        return kind, f"The published title begins \u201c{prefix.group().strip(' :.')}\u201d."
    return "", ""


def _is_notice(item: dict) -> bool:
    """Whether a record is a retraction notice or similar, rather than the work itself."""
    titles = item.get("title") or []
    if titles and _RETRACTED_TITLE_RE.match(titles[0]):
        return False  # the retracted work, titled "RETRACTED: ..."
    return any(update.get("type") in _UPDATE_WORDS for update in item.get("update-to") or [])


def _with_retraction(
    result: ReferenceResult, item: dict, notices=None, *, found_by_search: bool = False
) -> ReferenceResult:
    """Attach retraction information when the record is the cited work.

    A record reached through the reference's own DOI is the cited work unless
    its title differs. A record found by searching must agree on title, year
    and first author, since a same-titled record may be another version.
    """
    if result.status == MISMATCH and "different work" in result.detail:
        return result
    if found_by_search and result.status != CONFIRMED:
        return result
    kind, detail = retraction_status(item, notices)
    if not kind:
        return result
    return ReferenceResult(
        result.reference,
        result.status,
        result.detail,
        result.matched_doi,
        retraction=kind,
        retraction_detail=detail,
    )


def _item_years(item: dict) -> set[int]:
    years = set()
    for field_name in ("issued", "published", "published-print", "published-online"):
        parts = (item.get(field_name) or {}).get("date-parts") or [[]]
        if parts[0] and isinstance(parts[0][0], int):
            years.add(parts[0][0])
    return years


def _compare(reference: Reference, item: dict, threshold: float) -> ReferenceResult:
    """Compare a reference with the Crossref record believed to be the same work."""
    title = _item_title(item)
    doi = item.get("DOI", "")
    record_years = _item_years(item)
    described = f"\u201c{title}\u201d" + (f" ({min(record_years)})" if record_years else "")

    if _title_score(title, reference) < threshold:
        return ReferenceResult(
            reference, MISMATCH, f"The DOI belongs to a different work: {described}.", doi
        )

    given_years = {int(year) for year in _YEAR_RE.findall(reference.year or reference.text)}
    if given_years and record_years:
        gap = min(abs(given - record) for given in given_years for record in record_years)
        if gap > 1:
            return ReferenceResult(
                reference,
                MISMATCH,
                f"The year differs: the published record gives {min(record_years)} "
                "(it may be a reprint or a later edition).",
                doi,
            )

    families = [author.get("family", "") for author in item.get("author") or []]
    if families and families[0]:
        given = set(_tokens(reference.text))
        if not set(_tokens(families[0])) <= given:
            return ReferenceResult(
                reference,
                MISMATCH,
                f"The first author differs: the published record gives {families[0]}.",
                doi,
            )
    return ReferenceResult(reference, CONFIRMED, described, doi)


def verify_reference(reference: Reference, fetch: Fetch = http_fetch) -> ReferenceResult:
    """Look one reference up and report what was found."""
    if reference.doi:
        quoted = urllib.parse.quote(reference.doi, safe="/")
        status, data = fetch(f"{CROSSREF_WORKS_URL}/{quoted}")
        if status == 200 and data:
            item = data.get("message", {})
            return _with_retraction(_compare(reference, item, threshold=0.6), item)
        if status == 404:
            handle_status, handle = fetch(f"{DOI_HANDLE_URL}{quoted}")
            if handle_status == 200 and (handle or {}).get("responseCode") == 1:
                return ReferenceResult(
                    reference, SKIPPED, "The DOI is registered outside Crossref.", reference.doi
                )
            return ReferenceResult(reference, DOI_MISSING, f"DOI {reference.doi} does not exist.")
        return ReferenceResult(reference, ERROR, f"Lookup failed (HTTP {status}).")

    if reference.kind in _NOT_INDEXED_TYPES or _NOT_INDEXED_RE.search(reference.text):
        return ReferenceResult(reference, SKIPPED, "Books, theses and preprints are not checked.")

    query = urllib.parse.urlencode(
        {
            "query.bibliographic": reference.text[:400],
            "rows": 5,
            "select": _SEARCH_FIELDS,
        }
    )
    status, data = fetch(f"{CROSSREF_WORKS_URL}?{query}")
    if status != 200 or not data:
        return ReferenceResult(reference, ERROR, f"Lookup failed (HTTP {status}).")

    threshold = 0.85 if reference.title else 0.9
    items = data.get("message", {}).get("items") or []
    # A retraction notice shares the work's title; it is evidence, not a match.
    notices = {
        (update.get("DOI") or "").lower(): update
        for item in items
        if _is_notice(item)
        for update in item.get("update-to") or []
        if update.get("type") in _UPDATE_WORDS
    }
    scored = sorted(
        (
            (_title_score(_item_title(item), reference), item)
            for item in items
            if not _is_notice(item)
        ),
        key=lambda pair: -pair[0],
    )
    matches = [
        _with_retraction(_compare(reference, item, threshold), item, notices, found_by_search=True)
        for score, item in scored
        if score >= threshold
    ]
    if not matches:
        return ReferenceResult(reference, NOT_FOUND, "No matching record was found in Crossref.")
    # Several records can share a title (reprints, editions); prefer one that agrees.
    return next((match for match in matches if match.status == CONFIRMED), matches[0])


def verify_references(
    references: list[Reference],
    fetch: Fetch = http_fetch,
    on_progress: Callable[[int, int], None] | None = None,
    max_workers: int | None = None,
) -> list[ReferenceResult]:
    """Look up each reference, in order. A failed lookup becomes an ``error`` result.

    Every request holds one of the pool's process-wide slots while it runs, so all sessions
    together send no more requests at a time than Crossref allows: one in the public pool,
    three with ``CROSSREF_MAILTO`` set. ``max_workers`` defaults to that number. Once
    Crossref has answered 429 (too many requests) after its retries, the references not yet
    sent are not sent, and are reported as errors.
    """
    pool = crossref_pool()
    slot = PACER.slot(pool)
    stop = threading.Event()

    def paced(url: str) -> tuple[int, dict | None]:
        with slot:
            status, data = fetch(url)
        if status == 429:
            stop.set()
        return status, data

    def check(reference: Reference) -> ReferenceResult:
        if stop.is_set():
            return ReferenceResult(
                reference, ERROR, "Not looked up: Crossref asked for fewer requests."
            )
        try:
            return verify_reference(reference, paced)
        except ReferenceCheckError as exc:
            return ReferenceResult(reference, ERROR, f"Lookup failed: {exc}")

    results: list[ReferenceResult | None] = [None] * len(references)
    with ThreadPoolExecutor(max_workers=max_workers or pool.concurrency) as executor:
        futures = {executor.submit(check, ref): index for index, ref in enumerate(references)}
        for done, future in enumerate(as_completed(futures), start=1):
            results[futures[future]] = future.result()
            if on_progress:
                on_progress(done, len(references))
    return [result for result in results if result is not None]


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def _quotes(results: list[ReferenceResult], limit: int = 8) -> tuple[Quote, ...]:
    return tuple(
        Quote(
            text=result.reference.text[:300], location=f"{result.reference.label}: {result.detail}"
        )
        for result in results[:limit]
    )


def _retraction_quotes(results: list[ReferenceResult], limit: int = 8) -> tuple[Quote, ...]:
    return tuple(
        Quote(
            text=result.reference.text[:300],
            location=f"{result.reference.label}: {result.retraction_detail}",
        )
        for result in results[:limit]
    )


def _count(results: list[ReferenceResult], noun: str = "reference") -> str:
    return f"{len(results)} {noun if len(results) == 1 else noun + 's'}"


def reference_findings(results: list[ReferenceResult]) -> tuple[list[str], list[Finding]]:
    """Summary lines and findings for a set of lookup results."""
    by_status: dict[str, list[ReferenceResult]] = {}
    for result in results:
        by_status.setdefault(result.status, []).append(result)

    checked = len(results) - len(by_status.get(SKIPPED, [])) - len(by_status.get(ERROR, []))
    summary = [
        f"References checked online: {len(by_status.get(CONFIRMED, []))} of {checked} "
        "confirmed against Crossref."
    ]
    if by_status.get(SKIPPED):
        summary.append(
            f"{_count(by_status[SKIPPED])} not checked online (books, theses, preprints "
            "and DOIs registered elsewhere)."
        )
    if by_status.get(ERROR):
        summary.append(f"{_count(by_status[ERROR])} could not be looked up; try again later.")

    findings = []
    retracted = [result for result in results if result.retraction in RETRACTED]
    concerned = [result for result in results if result.retraction in CONCERN]
    if by_status.get(CONFIRMED) or by_status.get(MISMATCH):
        summary.append(
            "Retractions were checked for the references found in Crossref, whose records "
            "include data from Retraction Watch."
        )
    if retracted:
        findings.append(
            Finding(
                severity="high",
                category="References",
                title=f"{_count(retracted, 'cited work')} "
                f"{'has' if len(retracted) == 1 else 'have'} been retracted or withdrawn",
                detail="Crossref records a retraction or withdrawal for "
                + ("this work." if len(retracted) == 1 else "these works."),
                quotes=_retraction_quotes(retracted),
                suggestion="Replace each one with sound work. If you cite it on purpose, say "
                "in the text that it was retracted and cite the retraction notice too.",
            )
        )
    if concerned:
        findings.append(
            Finding(
                severity="medium",
                category="References",
                title=f"{_count(concerned, 'cited work')} "
                f"{'has' if len(concerned) == 1 else 'have'} an expression of concern or a "
                "partial retraction",
                detail="The publisher has warned readers about "
                + ("this work." if len(concerned) == 1 else "these works."),
                quotes=_retraction_quotes(concerned),
                suggestion="Read the notice and decide whether the work still supports your "
                "argument.",
            )
        )
    if by_status.get(DOI_MISSING):
        group = by_status[DOI_MISSING]
        findings.append(
            Finding(
                severity="high",
                category="References",
                title=f"{_count(group)} with a DOI that does not exist",
                detail="These DOIs are not registered. A reader following them will reach nothing.",
                quotes=_quotes(group),
                suggestion="Correct each DOI from the publisher's page, or check the reference "
                "is real.",
            )
        )
    if by_status.get(MISMATCH):
        group = by_status[MISMATCH]
        findings.append(
            Finding(
                severity="medium",
                category="References",
                title=f"{_count(group)} {'disagrees' if len(group) == 1 else 'disagree'} "
                "with the published record",
                detail="A published record was found, but a detail in your reference differs.",
                quotes=_quotes(group),
                suggestion="Compare each one with the publisher's page and correct the reference.",
            )
        )
    if by_status.get(NOT_FOUND):
        group = by_status[NOT_FOUND]
        findings.append(
            Finding(
                severity="medium",
                category="References",
                title=f"{_count(group)} not found in Crossref",
                detail="No matching record was found. Crossref does not index everything, so "
                "this is a prompt to check, not proof of an error.",
                quotes=_quotes(group),
                suggestion="Confirm each one by hand, and add a DOI where the work has one.",
            )
        )
    return summary, findings
