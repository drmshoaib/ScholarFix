"""Tests for passage planning, paragraph rewriting and the tracked-changes export."""

from __future__ import annotations

import re
from io import BytesIO
from types import SimpleNamespace

import pytest

from utils.diff_utils import word_diff
from utils.sections import latex_body, latex_sections, list_sections

pytest.importorskip("openai")

from feedback.rewrite import (  # noqa: E402
    RewriteItem,
    final_text,
    limit_passages,
    plan_latex_passages,
    plan_passages,
    rewrite_passages,
)

LATEX = r"""\documentclass{article}
\begin{document}
\begin{abstract}
We study mixing in a stratified estuary with a simple two-layer box model.
\end{abstract}

\section{Introduction}
Vertical mixing controls the exchange of salt and heat between layers \cite{a}.

\begin{equation}
  V \frac{dS}{dt} = Q (S_0 - S)
\end{equation}

Here $Q$ is the river discharge, which we take from the gauge record at the weir.

\section*{Methods}
Short text.

\section{References}
Not prose.
\bibliography{refs}
\end{document}
"""


PASSAGE_RE = re.compile(r"<<<PASSAGE (\w+)>>>\n(.*)\n<<<END \1>>>", flags=re.DOTALL)


def passage_of(messages: list[dict[str, str]]) -> str:
    """The passage inside the delimiters of the user message."""
    return PASSAGE_RE.search(messages[-1]["content"]).group(2)


class FakeClient:
    """Stands in for the OpenAI client: prefixes each passage, or fails on request."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        messages = kwargs["messages"]
        self.prompts.append("\n".join(message["content"] for message in messages))
        passage = passage_of(messages)
        if "FAIL" in passage:
            raise RuntimeError("service unavailable")
        message = SimpleNamespace(content=f"Rewritten: {passage}")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def test_word_diff_groups_changes() -> None:
    assert word_diff("the quick brown fox", "the slow brown fox jumps") == [
        ("equal", "the"),
        ("delete", "quick"),
        ("insert", "slow"),
        ("equal", "brown fox"),
        ("insert", "jumps"),
    ]
    assert word_diff("same text", "same  text") == [("equal", "same text")]


def test_list_sections_skips_reference_list() -> None:
    text = (
        "Abstract\nWe study clarity.\n\n1. Introduction\nClarity matters.\n\n"
        "References\n[1] A.\n"
    )

    assert list_sections(text) == [
        ("Abstract", "We study clarity."),
        ("Introduction", "Clarity matters."),
    ]


def test_latex_sections_and_body() -> None:
    sections = dict(latex_sections(LATEX))

    assert list(sections) == ["Abstract", "Introduction", "Methods"]
    assert sections["Abstract"].startswith("We study mixing")
    assert r"\begin{equation}" in sections["Introduction"]
    assert r"\bibliography" not in latex_body(LATEX)


def test_plan_passages_splits_long_paragraphs_at_sentences() -> None:
    sentence = "This sentence has exactly eight words in it. "
    passages = plan_passages("Results\n" + sentence * 10 + "\n\nToo short.", max_chars=200)

    assert all(len(text) <= 200 for text, _ in passages)
    assert all(text.endswith(".") for text, _ in passages)
    assert [rewritable for _, rewritable in passages][-1] is False
    assert sum(rewritable for _, rewritable in passages) == len(passages) - 1


def test_plan_latex_passages_leaves_equations_alone() -> None:
    passages = plan_latex_passages(dict(latex_sections(LATEX))["Introduction"])

    assert [rewritable for _, rewritable in passages] == [True, False, True]
    assert passages[1][0].startswith(r"\begin{equation}")


def test_limit_passages_cuts_at_passage_boundary() -> None:
    passages = [("a" * 60, True), ("b" * 60, True), ("c" * 60, True)]

    assert limit_passages(passages, 130) == (passages[:2], True)
    assert limit_passages(passages, 500) == (passages, False)
    assert limit_passages(passages, 10) == (passages[:1], True)


def test_rewrite_passages_keeps_alignment_and_survives_failures() -> None:
    client = FakeClient()
    passages = [
        ("The first paragraph has enough words to count as prose here.", True),
        ("Fig. 1", False),
        ("FAIL this paragraph also has enough words to count as prose.", True),
    ]
    progress: list[tuple[int, int]] = []

    items = rewrite_passages(
        passages, client=client, on_progress=lambda done, total: progress.append((done, total))
    )

    assert [item.original for item in items] == [text for text, _ in passages]
    assert items[0].rewrite.startswith("Rewritten: The first paragraph")
    assert items[0].changed
    assert not items[1].changed and not items[1].error
    assert not items[2].changed and items[2].error == "service unavailable"
    assert sorted(progress) == [(1, 2), (2, 2)]
    assert len(client.prompts) == 2


def test_rewrite_passages_adds_latex_instruction() -> None:
    client = FakeClient()

    rewrite_passages(
        [("Here $Q$ is the river discharge taken from the gauge record at the weir.", True)],
        latex=True,
        instruction="Keep the sentence structure.",
        client=client,
    )

    assert "Keep the sentence structure." in client.prompts[0]
    assert "The text is LaTeX source." in client.prompts[0]


def test_final_text_uses_accepted_rewrites() -> None:
    items = [RewriteItem("one", "ONE"), RewriteItem("two", "TWO")]

    assert final_text(items, [True, False]) == "ONE\n\ntwo"


def test_tracked_changes_docx_records_revisions() -> None:
    docx = pytest.importorskip("docx")
    from reports.docx_generator import generate_tracked_changes_docx

    items = [
        RewriteItem("The quick brown fox.", "The slow brown fox jumps."),
        RewriteItem("Declined paragraph stays.", "Declined paragraph changes."),
        RewriteItem("Unchanged \x0bparagraph.", "Unchanged \x0bparagraph."),
    ]
    data = generate_tracked_changes_docx("Paper: Introduction", items, [True, False, False])

    document = docx.Document(BytesIO(data))
    xml = document.element.xml
    assert xml.count("<w:ins ") == 2
    assert xml.count("<w:del ") == 2
    assert "<w:delText" in xml and "quick" in xml
    assert 'w:author="ScholarFix"' in xml
    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    assert paragraphs[0] == "Paper: Introduction"
    assert "Declined paragraph stays." in paragraphs
    assert "Unchanged paragraph." in paragraphs
