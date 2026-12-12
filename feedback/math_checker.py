"""Lightweight mathematical-notation checks.

The check asks one question: does the text hold any mathematical notation? Each kind of
notation (``$...$``, ``\\(...\\)``, ``\\[...\\]``, an equation environment, ``f(x)`` and
``x_i``) is tested on its own, in time linear in the length of the text (SEC-1). The tests
accept the same texts as the single regular expression they replace, which scanned to the
end of the text for every opener without a closer and took seconds on a few kilobytes of
hostile input.
"""

from __future__ import annotations

import re

_DOLLAR_MATH_RE = re.compile(r"\$[^$]+\$")
# A one-letter function applied to something: f(x). The closing bracket is checked separately.
_FUNCTION_START_RE = re.compile(r"\b[A-Za-z]\((?=[^)])")
_SUBSCRIPT_RE = re.compile(r"\b[A-Za-z]_[A-Za-z0-9]+\b")
_DELIMITERS = (
    ("\\(", "\\)"),
    ("\\[", "\\]"),
    ("\\begin{equation}", "\\end{equation}"),
)


def _delimited(text: str, opener: str, closer: str) -> bool:
    """Whether some ``opener`` is followed, after at least one character, by ``closer``.

    The first opener has the most text after it, so it is the only one that needs looking at.
    """
    start = text.find(opener)
    return start != -1 and text.find(closer, start + len(opener) + 1) != -1


def has_math(text: str) -> bool:
    """Whether the text holds mathematical notation: TeX delimiters, f(x) or x_i."""
    if _DOLLAR_MATH_RE.search(text) or _SUBSCRIPT_RE.search(text):
        return True
    if any(_delimited(text, opener, closer) for opener, closer in _DELIMITERS):
        return True
    # f(x): a letter, "(", something other than ")", and a ")" later on. The earliest such
    # opening has the most text after it.
    function = _FUNCTION_START_RE.search(text)
    return function is not None and text.rfind(")") > function.end()


def check_math_definitions(text: str) -> list[str]:
    """Return lightweight observations about mathematical notation."""
    if not has_math(text):
        return ["No math expressions detected."]

    definition_markers = ("where", "defined as", "denote", "denotes", "let ")
    if not any(marker in text.lower() for marker in definition_markers):
        return [
            "Mathematical notation detected; verify variables are defined near first use."
        ]

    return ["Math expressions detected; no obvious definition issue found."]
