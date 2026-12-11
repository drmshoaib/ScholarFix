"""Tests for readability helpers."""

from __future__ import annotations

from utils.text_metrics import (
    count_syllables,
    flesch_label,
    readability_metrics,
    split_sentences,
)


def test_count_syllables_handles_empty_and_words() -> None:
    assert count_syllables("") == 0
    assert count_syllables("review") >= 1
    assert count_syllables("academic") >= 3


def test_readability_metrics_preserve_expected_shape() -> None:
    metrics = readability_metrics("This is a short sentence. This is another.")

    assert metrics["words"] == 8
    assert metrics["sentences"] == 2
    assert metrics["avg_sentence_len"] == 4.0
    assert isinstance(metrics["flesch"], float)


def test_readability_metrics_empty_text() -> None:
    metrics = readability_metrics("   ")

    assert metrics == {
        "words": 0,
        "sentences": 0,
        "avg_sentence_len": 0.0,
        "flesch": None,
    }
    assert flesch_label(metrics["flesch"]) == "N/A"


def test_flesch_label_boundaries() -> None:
    assert flesch_label(95) == "Very easy"
    assert flesch_label(65) == "Standard"
    assert flesch_label(20) == "Very confusing"


def test_split_sentences_keeps_abbreviations_and_decimals_together() -> None:
    sentences = split_sentences(
        "1 Introduction\n"
        "Fig. 3 shows, e.g., that x = 0.5 in Smith et al. 2020. J. Smith agreed (see Sec. 2).\n"
        "Was it so? Yes."
    )

    assert sentences == [
        "Fig. 3 shows, e.g., that x = 0.5 in Smith et al. 2020.",
        "J. Smith agreed (see Sec. 2).",
        "Was it so?",
        "Yes.",
    ]


def test_split_sentences_joins_wrapped_lines() -> None:
    assert split_sentences("This sentence is wrapped\nacross two lines.") == [
        "This sentence is wrapped across two lines."
    ]
