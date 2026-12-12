"""Timing tests for the code that reads uploaded text (SEC-1 in docs/SECURITY_REVIEW.md).

Python's ``re`` module keeps the interpreter lock for the whole of a match, so one slow
match stalls every session on the server, not only the visitor who uploaded the file.
Each test below runs one check on hostile input and fails if it is still running after a
deadline. A SIGALRM timer interrupts a long match, so a vulnerable check costs the suite
about one deadline, not the minutes it would take to finish.

The inputs are small (12 to 210 kB) next to the 25 MB upload limit. On the review machine
the current code took between 5 s and well over 8 s on each, and the time grows with the
square of the input size or worse, so a full-size upload would run for hours. A linear
implementation finishes each one in milliseconds.
"""

from __future__ import annotations

import itertools
import signal
import string
import time
from collections.abc import Callable

import pytest

from bibtex.bib_matcher import parse_bibtex
from feedback.citation_checker import CitationReport, analyse_citations, extract_numeric_citations
from feedback.findings import acronym_finding, build_findings, repeated_word_finding
from feedback.journal_checker import manuscript_facts
from feedback.math_checker import check_math_definitions
from feedback.rewrite import plan_latex_passages
from utils.sections import latex_sections
from utils.text_metrics import readability_metrics

DEADLINE_SECONDS = 1.0

pytestmark = pytest.mark.skipif(
    not hasattr(signal, "setitimer"), reason="the deadline needs SIGALRM (Unix only)"
)


class DeadlineExceeded(Exception):
    """Raised by the timer when a check runs past its deadline."""


def run_within(function: Callable[[str], object], argument: str, seconds: float) -> float:
    """Call ``function(argument)``; raise ``DeadlineExceeded`` if it runs past ``seconds``."""

    def on_alarm(_signum, _frame):
        raise DeadlineExceeded(f"still running after {seconds} s")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    start = time.perf_counter()
    try:
        function(argument)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    return time.perf_counter() - start


def repeated_word_pairs(characters: int) -> str:
    """Distinct doubled words ("aaaa aaaa aaab aaab ..."), each one a repeated-word finding."""
    pieces, total = [], 0
    for letters in itertools.product(string.ascii_lowercase, repeat=4):
        word = "".join(letters)
        pieces.append(f"{word} {word} ")
        total += 2 * len(word) + 2
        if total >= characters:
            break
    return "".join(pieces)


def distinct_acronyms(characters: int) -> str:
    """Distinct three-letter acronyms, each used twice and never defined."""
    pieces, total = ["see "], 4
    for letters in itertools.product(string.ascii_uppercase, repeat=3):
        acronym = "".join(letters)
        pieces.append(f"{acronym} {acronym} ")
        total += 2 * len(acronym) + 2
        if total >= characters:
            break
    return "".join(pieces)


# (identifier, function under test, hostile input, where the slow code is)
HOSTILE_INPUTS = [
    (
        "narrative-citation-long-word",
        analyse_citations,
        "A" * 12_000,
        "feedback/citation_checker.py _NARRATIVE_RE: no word boundary before the name",
    ),
    (
        "cite-command-letters",
        analyse_citations,
        "\\" + "cite" * 7_500,
        "bibtex/bib_matcher.py _CITE_RE: [A-Za-z]*cite[A-Za-z]* backtracks over every 'cite'",
    ),
    (
        "math-unclosed-inline",
        check_math_definitions,
        "\\(" * 30_000,
        "feedback/math_checker.py MATH_PATTERN: \\(.+?\\) scans to the end for each opener",
    ),
    (
        "math-unclosed-function",
        check_math_definitions,
        "a(" * 90_000,
        "feedback/math_checker.py MATH_PATTERN: [A-Za-z]\\([^)]+\\) without a closing bracket",
    ),
    (
        "math-unclosed-equation",
        check_math_definitions,
        "\\begin{equation}" * 8_000,
        "feedback/math_checker.py MATH_PATTERN: equation environment without \\end",
    ),
    (
        "latex-optional-argument",
        extract_numeric_citations,
        "\\a[" * 70_000,
        "feedback/citation_checker.py _LATEX_OPTIONAL_ARG_RE: [^\\]]* without a closing ]",
    ),
    (
        "bibtex-unbalanced-entries",
        parse_bibtex,
        "@a{x,\n" * 5_000,
        "bibtex/bib_matcher.py parse_bibtex: every unbalanced entry scans to the end",
    ),
    (
        "acronyms-many-distinct",
        acronym_finding,
        distinct_acronyms(60_000),
        "feedback/findings.py acronym_finding: one full-text search per acronym",
    ),
    (
        "repeated-words-many-distinct",
        repeated_word_finding,
        repeated_word_pairs(100_000),
        "feedback/findings.py repeated_word_finding: a section lookup for every repetition",
    ),
    (
        "latex-abstract-unclosed",
        latex_sections,
        "\\begin{abstract}" * 8_000,
        "utils/sections.py _LATEX_ABSTRACT_RE: abstract environment without \\end",
    ),
    (
        "journal-bibliography-markup",
        lambda source: manuscript_facts("Short text.", CitationReport(), source=source),
        "\\begin{thebibliography}\\bibitem{k} " + "\\a[" * 70_000,
        "feedback/journal_checker.py _LATEX_MARKUP_RE: optional argument without ]",
    ),
    (
        "rewrite-planning-markup",
        plan_latex_passages,
        "\\(" * 30_000,
        "feedback/rewrite.py _LATEX_MARKUP_RE: \\(.*?\\) without a closing \\)",
    ),
]


@pytest.mark.parametrize(
    ("function", "hostile"),
    [pytest.param(function, text, id=name) for name, function, text, _where in HOSTILE_INPUTS],
)
def test_checks_finish_quickly_on_hostile_input(function, hostile: str) -> None:
    run_within(function, hostile, DEADLINE_SECONDS)


@pytest.mark.parametrize(
    ("function", "hostile"),
    [pytest.param(function, text, id=name) for name, function, text, _where in HOSTILE_INPUTS],
)
def test_checks_stay_linear_when_hostile_input_grows(function, hostile: str) -> None:
    """The same inputs repeated to about 1 MB still finish in a few seconds.

    A quadratic scan that passes at 12 to 210 kB would take minutes at this size, so this
    shows that the time grows with the length of the text and not with its square.
    """
    text = hostile * max(1, 1_000_000 // len(hostile))
    run_within(function, text, 5.0)


def realistic_manuscript(characters: int) -> str:
    paragraph = (
        "Introduction\n\nThe estuary exchange was measured at three sites (Smith et al., 2020; "
        "Jones and Brown, 2019). We define $x_i$ as the salinity at site i, where the mean is "
        "R(t) and the flux is F_s [3]. The results show that the the mixing increases with "
        "tidal range, as reported by Garcia (2021). Table 2 lists the NOAA and USGS stations "
        "used in the CFD runs.\n\n"
    )
    body = paragraph * (characters // len(paragraph))
    return body + "\nReferences\n[1] A. Smith. Title one. 2020.\n[2] B. Jones. Title. 2019.\n"


def test_checks_on_a_large_ordinary_manuscript_are_fast() -> None:
    """About 1 MB of ordinary prose (a long thesis) goes through every check in seconds."""
    text = realistic_manuscript(1_000_000)

    def all_checks(manuscript: str) -> None:
        report = analyse_citations(manuscript)
        build_findings(manuscript, report, check_math_definitions(manuscript))
        readability_metrics(manuscript)

    assert run_within(all_checks, text, 10.0) < 10.0
