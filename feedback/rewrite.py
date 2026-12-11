"""Rewrite a section passage by passage.

A section is cut into passages (paragraphs, or groups of sentences when a
paragraph is long), each passage is rewritten on its own, and the results come
back aligned with the originals. That alignment is what lets the author accept
or keep each paragraph and lets the export show tracked changes.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from feedback.ai_suggestions import RewriteError, get_client, suggest_rewording
from utils.text_metrics import split_paragraphs, split_sentences

PASSAGE_MAX_CHARS = 1500
MIN_PROSE_WORDS = 8

LATEX_INSTRUCTION = (
    "The text is LaTeX source. Keep every command, environment, mathematical expression, "
    "citation key, label and cross-reference exactly as written, and change only the prose."
)

_LATEX_NON_PROSE_RE = re.compile(
    r"^\s*\\begin\{(?:equation|align|gather|multline|eqnarray|figure|table|tabular|"
    r"thebibliography|lstlisting|verbatim|tikzpicture|algorithm)\*?\}"
)
_LATEX_MARKUP_RE = re.compile(
    r"\$[^$]*\$|\\\[.*?\\\]|\\\(.*?\\\)|(?<!\\)%.*|\\[A-Za-z@]+\*?(?:\[[^\]]*\])*", flags=re.DOTALL
)
_PROSE_WORD_RE = re.compile(r"[A-Za-z]{2,}")


@dataclass
class RewriteItem:
    """One passage and its suggested rewrite.

    ``rewrite`` equals ``original`` when the passage was not sent (too short,
    or not prose) or when the request failed; ``error`` is set in the latter case.
    """

    original: str
    rewrite: str
    error: str = ""

    @property
    def changed(self) -> bool:
        """Whether the rewrite differs from the original in more than spacing."""
        return self.rewrite.split() != self.original.split()


def _prose_word_count(text: str, latex: bool) -> int:
    if latex:
        text = _LATEX_MARKUP_RE.sub(" ", text)
    return len(_PROSE_WORD_RE.findall(text))


def plan_passages(text: str, max_chars: int = PASSAGE_MAX_CHARS) -> list[tuple[str, bool]]:
    """Cut plain text into ``(passage, rewritable)`` pairs.

    Paragraphs longer than ``max_chars`` are divided at sentence boundaries.
    Passages with too few words to be prose are marked as not rewritable.
    """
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


def limit_passages(
    passages: list[tuple[str, bool]], max_chars: int
) -> tuple[list[tuple[str, bool]], bool]:
    """Keep leading passages within ``max_chars``. Returns the kept list and whether it was cut."""
    kept = []
    total = 0
    for passage, rewritable in passages:
        if kept and total + len(passage) > max_chars:
            return kept, True
        kept.append((passage, rewritable))
        total += len(passage)
    return kept, False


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
) -> list[RewriteItem]:
    """Rewrite each rewritable passage and return items aligned with ``passages``.

    A passage whose request fails keeps its original text and records the error,
    so one failure does not lose the rest of the section. ``on_progress`` is
    called on the calling thread with ``(done, total)`` after each request.
    Raises ``RewriteError`` only when no client can be created.
    """
    items = [RewriteItem(original=text, rewrite=text) for text, _ in passages]
    todo = [index for index, (_, rewritable) in enumerate(passages) if rewritable]
    if not todo:
        return items

    if client is None:
        try:
            client = get_client()
        except Exception as exc:
            raise RewriteError(str(exc)) from exc

    full_instruction = f"{instruction} {LATEX_INSTRUCTION}".strip() if latex else instruction

    def rewrite_one(index: int) -> str:
        return suggest_rewording(
            passages[index][0],
            tone=tone,
            audience=audience,
            model=model,
            max_chars=PASSAGE_MAX_CHARS * 4,
            temperature=temperature,
            instruction=full_instruction,
            client=client,
        )

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(rewrite_one, index): index for index in todo}
        for done, future in enumerate(as_completed(futures), start=1):
            index = futures[future]
            try:
                items[index].rewrite = future.result()
            except RewriteError as exc:
                items[index].error = str(exc)
            if on_progress:
                on_progress(done, len(todo))
    return items


def final_text(items: list[RewriteItem], accepted: list[bool]) -> str:
    """Join the section using the rewrite where accepted and the original elsewhere."""
    return "\n\n".join(
        item.rewrite if use_rewrite else item.original
        for item, use_rewrite in zip(items, accepted, strict=True)
    )
