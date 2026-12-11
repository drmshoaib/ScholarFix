"""Lightweight readability metrics used by the Streamlit app."""

from __future__ import annotations

import re


def count_syllables(word: str) -> int:
    """Estimate syllables in an English word without external dependencies."""
    word = re.sub(r"[^a-zA-Z]", "", word).lower()
    if not word:
        return 0

    vowels = "aeiouy"
    count = 0
    previous_was_vowel = False
    for character in word:
        is_vowel = character in vowels
        if is_vowel and not previous_was_vowel:
            count += 1
        previous_was_vowel = is_vowel

    if word.endswith("e") and count > 1:
        count -= 1

    return max(count, 1)


_ABBREVIATIONS = {
    "e.g", "i.e", "et al", "al", "fig", "figs", "eq", "eqs", "eqn", "sec", "ref", "refs",
    "vs", "cf", "dr", "prof", "mr", "mrs", "ms", "no", "nos", "vol", "pp", "p", "ch",
    "approx", "resp", "st", "inc", "ltd", "etc",
}  # fmt: skip
_SENTENCE_BREAK_RE = re.compile(
    r"(?<=[.!?])[\"'\u201d\u2019)\]]*\s+(?=[\"'\u201c\u2018(\[]*[A-Z0-9])"
)
_TERMINATED_RE = re.compile(r"[.,;:!?\-\u2013\u2014]$")


def split_paragraphs(text: str) -> list[str]:
    """Join wrapped lines into paragraphs, dropping headings and other short labels."""
    paragraphs: list[str] = []
    current: list[str] = []
    lines = [line.strip() for line in text.splitlines()] + [""]
    for index, line in enumerate(lines):
        following = lines[index + 1] if index + 1 < len(lines) else ""
        # A heading is short, unpunctuated and not continued in lower case on the next line.
        is_label = (
            bool(line)
            and len(line.split()) <= 5
            and not _TERMINATED_RE.search(line)
            and not line[0].islower()
            and not following[:1].islower()
        )
        if not line or is_label:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        current.append(line)
    return paragraphs


def split_sentences(text: str) -> list[str]:
    """Split prose into sentences.

    Abbreviations ("e.g.", "Fig.", "et al."), initials and decimals do not end a
    sentence. Headings and other short unpunctuated lines are left out.
    """
    sentences: list[str] = []
    for paragraph in split_paragraphs(text):
        pending = ""
        for chunk in _SENTENCE_BREAK_RE.split(paragraph):
            pending = f"{pending} {chunk}".strip() if pending else chunk.strip()
            last_word = pending.rstrip(".!?\"')]").rsplit(None, 1)[-1:] or [""]
            token = last_word[0].lower().lstrip("(")
            is_abbreviation = pending.endswith(".") and (
                token in _ABBREVIATIONS or (len(token) == 1 and token.isalpha())
            )
            if is_abbreviation:
                continue
            if pending:
                sentences.append(pending)
            pending = ""
        if pending:
            sentences.append(pending)
    return sentences


def readability_metrics(text: str) -> dict[str, float | int | None]:
    """Return approximate word, sentence, and Flesch reading-ease metrics."""
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return {
            "words": 0,
            "sentences": 0,
            "avg_sentence_len": 0.0,
            "flesch": None,
        }

    sentences = split_sentences(text) or [clean]
    words = re.findall(r"\b[\w'-]+\b", clean)

    sentence_count = max(len(sentences), 1)
    word_count = max(len(words), 1)
    syllables = sum(count_syllables(word) for word in words)
    avg_sentence_len = word_count / sentence_count
    flesch = 206.835 - 1.015 * avg_sentence_len - 84.6 * (syllables / word_count)

    return {
        "words": word_count,
        "sentences": len(sentences),
        "avg_sentence_len": round(avg_sentence_len, 1),
        "flesch": round(flesch, 1),
    }


def flesch_label(score: float | None) -> str:
    """Map a Flesch score to a readable label."""
    if score is None:
        return "N/A"
    if score >= 90:
        return "Very easy"
    if score >= 80:
        return "Easy"
    if score >= 70:
        return "Fairly easy"
    if score >= 60:
        return "Standard"
    if score >= 50:
        return "Fairly difficult"
    if score >= 30:
        return "Difficult"
    return "Very confusing"
