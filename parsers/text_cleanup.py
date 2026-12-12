"""Character and line clean-up shared by the parsers.

Typeset PDFs carry ligature glyphs, soft hyphens and words split across
lines. Word files carry superscript runs that plain text would flatten
("previously1,2"). These helpers repair what can be repaired without guessing.
"""

from __future__ import annotations

import codecs
import re
from collections import Counter

LIGATURES = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
}
_CHARACTER_MAP = str.maketrans(
    {
        **LIGATURES,
        " ": " ",  # no-break space
        " ": " ",  # figure space
        " ": " ",  # thin space
        " ": " ",  # narrow no-break space
        "​": "",  # zero-width space
        "‌": "",
        "‍": "",
        "⁠": "",
        "﻿": "",
        "­": "",  # soft hyphen
        "‐": "-",  # hyphen
        "‑": "-",  # non-breaking hyphen
    }
)

SUPERSCRIPT_DIGITS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_SUPERSCRIPT_MAP = {
    **{str(digit): SUPERSCRIPT_DIGITS[digit] for digit in range(10)},
    "+": "⁺",
    "-": "⁻",
    "−": "⁻",
    "=": "⁼",
    "(": "⁽",
    ")": "⁾",
    ",": ",",
    "–": "–",
    " ": "",
}
_SUPERSCRIPTABLE_RE = re.compile(r"^[\d+\-−=(),– ]*\d[\d+\-−=(),– ]*$")

# A word broken at the end of a line: letters, then a hyphen.
_HYPHENATED_END_RE = re.compile(r"([^\W\d_]{1,40})-$")
_CONTINUATION_RE = re.compile(r"^([^\W\d_A-Z][^\W\d_]*)")
_WORD_RE = re.compile(r"[^\W\d_]+")


def normalise_characters(text: str) -> str:
    """Expand ligatures and replace invisible or unusual spacing characters."""
    return text.translate(_CHARACTER_MAP)


def to_superscript(text: str) -> str | None:
    """Unicode superscript form of digits, signs and separators, or ``None``.

    Only text made of digits, ``+``, ``-``, ``=``, brackets, commas and en
    dashes is converted, which covers citation markers (``1,2``, ``3–5``) and
    exponents (``-1``, ``2+``). Anything with letters is left alone.
    """
    stripped = text.strip()
    if not stripped or not _SUPERSCRIPTABLE_RE.match(stripped):
        return None
    return "".join(_SUPERSCRIPT_MAP.get(char, char) for char in stripped)


def word_counts(text: str) -> Counter[str]:
    """Lower-case word frequencies, used to decide how to join broken words."""
    return Counter(word.lower() for word in _WORD_RE.findall(text))


def _join_word(first: str, second: str, vocabulary: Counter[str]) -> str:
    """Join ``first-`` and ``second`` split at a line end, with or without the hyphen."""
    joined = (first + second).lower()
    hyphenated = f"{first}-{second}".lower()
    if vocabulary[joined]:
        return first + second
    if vocabulary[hyphenated] or (
        len(first) > 1
        and len(second) > 2
        and vocabulary[first.lower()]
        and vocabulary[second.lower()]
    ):
        return f"{first}-{second}"
    return first + second


def _break_positions(lines: list[str]) -> list[tuple[int, int, str, str]]:
    """``(line, continuation line, first part, second part)`` for each word broken at a line end."""
    breaks = []
    for index in range(len(lines) - 1):
        end = _HYPHENATED_END_RE.search(lines[index].rstrip())
        if not end:
            continue
        # The continuation is on the next non-empty line, at most one blank line away.
        next_index = index + 1
        if not lines[next_index].strip() and next_index + 1 < len(lines):
            next_index += 1
        start = _CONTINUATION_RE.match(lines[next_index].lstrip())
        if start:
            breaks.append((index, next_index, end.group(1), start.group(1)))
    return breaks


def join_hyphenated_lines(lines: list[str]) -> list[str]:
    """Rejoin words hyphenated at line ends.

    ``exam-`` followed by ``ple`` on the next line becomes ``example``. The
    hyphen is kept when the hyphenated form, or both halves as separate words,
    appear elsewhere in the text (``two-`` + ``dimensional``). A continuation
    that starts with a capital letter or a digit is left alone.
    """
    breaks = _break_positions(lines)
    if not breaks:
        return list(lines)
    vocabulary = word_counts("\n".join(lines))
    for line in lines:
        vocabulary.update(match.lower() for match in re.findall(r"[^\W\d_]+-[^\W\d_]+", line))
    # The fragments themselves are not evidence of anything.
    for _index, _next, first, second in breaks:
        vocabulary[first.lower()] -= 1
        vocabulary[second.lower()] -= 1

    result = list(lines)
    for index, next_index, first, second in breaks:
        line = result[index].rstrip()
        end = _HYPHENATED_END_RE.search(line)
        following = result[next_index].lstrip()
        start = _CONTINUATION_RE.match(following)
        if not end or not start or end.group(1) != first:
            continue  # an earlier join already consumed this line
        result[index] = line[: end.start()] + _join_word(first, second, vocabulary)
        rest = following[start.end() :]
        # Keep punctuation that closed the word ("ple." -> "example.").
        punctuation = re.match(r"^[.,;:!?)\]’'\"]+", rest)
        if punctuation:
            result[index] += punctuation.group()
            rest = rest[punctuation.end() :]
        result[next_index] = rest.lstrip()
        if next_index != index + 1:
            result[index + 1] = ""
    return result


# ---------------------------------------------------------------------------
# Decoding plain-text uploads (.tex, .bib)
# ---------------------------------------------------------------------------

# Byte-order marks, longest first: the UTF-32 LE mark begins with the UTF-16 LE one.
_BYTE_ORDER_MARKS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def _single_byte_fallback(error: UnicodeError) -> tuple[str, int]:
    """Read bytes that are not UTF-8 as Windows-1252; its five unused bytes become U+FFFD."""
    if not isinstance(error, UnicodeDecodeError):
        raise error
    return error.object[error.start : error.end].decode("cp1252", errors="replace"), error.end


codecs.register_error("scholarfix-cp1252", _single_byte_fallback)


def _utf16_without_mark(data: bytes) -> str | None:
    """``"utf-16-le"`` or ``"utf-16-be"`` when the start of ``data`` looks like UTF-16 text
    saved without a byte-order mark (every other byte zero), else ``None``."""
    sample = data[:4096]
    if len(sample) < 8 or b"\0" not in sample:
        return None
    even = sample[0::2].count(0) / len(sample[0::2])
    odd = sample[1::2].count(0) / len(sample[1::2])
    if odd > 0.4 and even < 0.05:
        return "utf-16-le"
    if even > 0.4 and odd < 0.05:
        return "utf-16-be"
    return None


def decode_text(data: bytes) -> tuple[str, bool]:
    """Decode an uploaded text file. Returns the text and whether some bytes had to be guessed.

    A byte-order mark (UTF-8, UTF-16 or UTF-32) decides the encoding when there is one, and
    UTF-16 without a mark is recognised by its zero bytes. Otherwise the file is read as UTF-8,
    and any byte that is not valid UTF-8 is read as Windows-1252, the usual single-byte
    encoding of older Western European files (a superset of Latin-1's printable characters).
    So a Latin-1 file keeps its accents, a UTF-8 file with a few stray Latin-1 bytes keeps
    both, and the five bytes Windows-1252 does not define become U+FFFD. Decoding never fails.
    """
    for mark, encoding in _BYTE_ORDER_MARKS:
        if data.startswith(mark):
            try:
                return data.decode(encoding), False
            except UnicodeDecodeError:
                return data.decode(encoding, errors="replace"), True
    wide = _utf16_without_mark(data)
    if wide:
        text = data.decode(wide, errors="replace")
        return text, "\ufffd" in text
    try:
        return data.decode("utf-8"), False
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="scholarfix-cp1252"), True
