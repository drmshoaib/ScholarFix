"""PDF text extraction.

PyMuPDF gives text in the order it is written in the file, which for many
journal PDFs interleaves the two columns of a page. This module reads each
line with its position instead, and then:

- orders two-column pages column by column, treating full-width lines
  (titles, wide figures, abstracts) as breaks between bands;
- drops running headers, footers and page numbers that repeat across pages,
  and rotated margin text such as preprint stamps;
- expands ligatures, rejoins words hyphenated at line ends and keeps
  superscript numbers (citation markers, exponents) as Unicode superscripts.

It also records per-page facts that ``parsers.quality`` uses to judge how far
the text can be trusted.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field

import fitz  # PyMuPDF

import config
from parsers.limits import DocumentTooLarge, check_pdf_page_content
from parsers.text_cleanup import join_hyphenated_lines, normalise_characters, to_superscript

# Ligatures are expanded by MuPDF when this flag is absent; images are not needed.
_TEXT_FLAGS = (
    fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP
) & ~fitz.TEXT_PRESERVE_LIGATURES
_MARGIN_SHARE = 0.08
_PAGE_NUMBER_RE = re.compile(
    r"^(?:page\s+)?(?:\d{1,4}|[ivxlc]{1,7})(?:\s*(?:/|of)\s*\d{1,4})?$", re.IGNORECASE
)


@dataclass
class _Span:
    x0: float
    x1: float
    text: str
    superscript: bool = False


@dataclass
class _Line:
    x0: float
    y0: float
    x1: float
    y1: float
    baseline: float
    size: float
    spans: list[_Span] = field(default_factory=list)

    @property
    def text(self) -> str:
        parts: list[str] = []
        previous: _Span | None = None
        for span in self.spans:
            gap = span.x0 - previous.x1 if previous else 0.0
            attached = span.superscript and gap < self.size
            if (
                previous
                and not attached
                and gap > 0.25 * self.size
                and not parts[-1].endswith(" ")
                and not span.text.startswith(" ")
            ):
                parts.append(" ")
            parts.append(span.text)
            previous = span
        return "".join(parts).strip()


@dataclass
class PdfPage:
    """What was read from one page."""

    number: int
    text: str
    characters: int
    image_coverage: float
    columns: int
    column_order_uncertain: bool = False


@dataclass
class PdfExtraction:
    """Text of a PDF and the facts needed to judge it."""

    text: str
    pages: list[PdfPage]
    repeated_lines_removed: int = 0
    superscripts_kept: int = 0


def _is_superscript(span: dict, line_size: float, baseline: float) -> bool:
    if span["flags"] & 1:
        return True
    raised = baseline - span["origin"][1]
    return span["size"] < 0.8 * line_size and raised > 0.2 * line_size


def _read_lines(page: fitz.Page) -> tuple[list[_Line], int]:
    """Horizontal text lines of a page, and the number of rotated lines left out."""
    lines: list[_Line] = []
    rotated = 0
    for block in page.get_text("dict", flags=_TEXT_FLAGS)["blocks"]:
        for line in block.get("lines", []):
            direction = line.get("dir", (1, 0))
            spans = [span for span in line["spans"] if span["text"].strip()]
            if not spans:
                continue
            if abs(direction[0] - 1) > 0.05 or abs(direction[1]) > 0.05:
                rotated += 1
                continue
            sizes = Counter()
            for span in spans:
                sizes[round(span["size"], 1)] += len(span["text"])
            size = sizes.most_common(1)[0][0]
            main = max(spans, key=lambda span: len(span["text"]) * (span["size"] >= size))
            baseline = main["origin"][1]
            built = _Line(*line["bbox"], baseline=baseline, size=size)
            for span in spans:
                text = normalise_characters(span["text"])
                superscript = False
                if _is_superscript(span, size, baseline):
                    converted = to_superscript(text)
                    if converted:
                        text, superscript = converted, True
                x0, _y0, x1, _y1 = span["bbox"]
                built.spans.append(_Span(x0, x1, text, superscript))
            lines.append(built)
    return lines, rotated


def _normalised(text: str) -> str:
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))


def _remove_running_lines(pages: list[list[_Line]], heights: list[float]) -> int:
    """Remove headers, footers and page numbers in the top and bottom margins."""
    candidates: list[list[tuple[_Line, str]]] = []
    seen: Counter[str] = Counter()
    for lines, height in zip(pages, heights, strict=True):
        in_margin = [
            (line, _normalised(line.text))
            for line in lines
            if line.y1 <= height * _MARGIN_SHARE or line.y0 >= height * (1 - _MARGIN_SHARE)
        ]
        candidates.append(in_margin)
        seen.update({key for _line, key in in_margin})

    threshold = max(2, round(0.4 * len(pages)))
    removed = 0
    for lines, in_margin in zip(pages, candidates, strict=True):
        for line, key in in_margin:
            if seen[key] >= threshold or _PAGE_NUMBER_RE.match(line.text.strip()):
                lines.remove(line)
                removed += 1
    return removed


def _split_at(line: _Line, gutter: float) -> list[_Line]:
    """Split a line whose spans sit on both sides of the gutter."""
    left = [span for span in line.spans if span.x1 <= gutter + 1]
    right = [span for span in line.spans if span.x0 >= gutter - 1]
    if not left or not right or len(left) + len(right) != len(line.spans):
        return [line]
    return [
        _Line(left[0].x0, line.y0, left[-1].x1, line.y1, line.baseline, line.size, left),
        _Line(right[0].x0, line.y0, right[-1].x1, line.y1, line.baseline, line.size, right),
    ]


def _aligned_share(starts: list[float], tolerance: float = 15.0) -> float:
    """Share of lines starting within ``tolerance`` of the most common start."""
    if not starts:
        return 0.0
    reference = statistics.median_low(sorted(starts)[: max(1, len(starts) // 2)])
    return sum(abs(start - reference) <= tolerance for start in starts) / len(starts)


def _find_gutter(lines: list[_Line], width: float) -> tuple[float | None, bool]:
    """The x position between two text columns, and whether the call was close."""
    if len(lines) < 10:
        return None, False
    left_edge = min(line.x0 for line in lines)
    right_edge = max(line.x1 for line in lines)
    text_width = right_edge - left_edge
    if text_width < 0.4 * width:
        return None, False
    narrow = [line for line in lines if line.x1 - line.x0 < 0.55 * text_width]
    if len(narrow) < 10:
        return None, False

    best: tuple[int, float] | None = None
    start = left_edge + 0.3 * text_width
    stop = left_edge + 0.7 * text_width
    position = start
    while position <= stop:
        crossing = sum(line.x0 < position - 1 and line.x1 > position + 1 for line in narrow)
        if best is None or crossing < best[0]:
            best = (crossing, position)
        position += 2.0
    crossing, gutter = best
    left = [line for line in narrow if line.x1 <= gutter + 1]
    right = [line for line in narrow if line.x0 >= gutter - 1]
    if (
        crossing > 0.1 * len(narrow)
        or len(left) < max(5, 0.2 * len(narrow))
        or len(right) < max(5, 0.2 * len(narrow))
        or _aligned_share([line.x0 for line in left]) < 0.5
        or _aligned_share([line.x0 for line in right]) < 0.5
        or min(line.x0 for line in right) > gutter + 0.15 * text_width
    ):
        return None, False
    return gutter, crossing > 0.04 * len(narrow)


def _as_superscript(line: _Line) -> list[_Span]:
    """The spans of a small raised line, converted to superscripts where possible."""
    spans = []
    for span in line.spans:
        converted = to_superscript(span.text)
        spans.append(_Span(span.x0, span.x1, converted, True) if converted else span)
    return spans


def _merge_same_baseline(lines: list[_Line]) -> list[_Line]:
    """Merge lines that share a baseline (an equation and its number, table cells).

    A smaller line raised above its neighbour is a superscript set on a line of
    its own; it is merged into that neighbour as superscript text.
    """
    merged: list[_Line] = []
    for line in lines:
        previous = merged[-1] if merged else None
        size = max(line.size, previous.size if previous else 0.0, 1.0)
        if previous and abs(previous.baseline - line.baseline) < 0.5 * size:
            main, other = (previous, line) if previous.size >= line.size else (line, previous)
            other_spans = other.spans
            if other.size < 0.8 * main.size and other.baseline < main.baseline - 0.15 * main.size:
                other_spans = _as_superscript(other)
            spans = sorted(main.spans + other_spans, key=lambda span: span.x0)
            merged[-1] = _Line(
                min(previous.x0, line.x0),
                min(previous.y0, line.y0),
                max(previous.x1, line.x1),
                max(previous.y1, line.y1),
                main.baseline,
                main.size,
                spans,
            )
        else:
            merged.append(line)
    return merged


def _column_text(lines: list[_Line], pitch: float) -> list[str]:
    """Lines of one column, with a blank line where the vertical gap marks a new paragraph."""
    output: list[str] = []
    previous: _Line | None = None
    merged = _merge_same_baseline(lines)
    if len(merged) >= 4:
        pitch = _line_pitch(merged)
    for line in merged:
        if previous and line.baseline - previous.baseline > 1.35 * pitch:
            output.append("")
        output.append(line.text)
        previous = line
    return output


def _line_pitch(lines: list[_Line]) -> float:
    gaps = [
        later.baseline - earlier.baseline
        for earlier, later in zip(lines, lines[1:], strict=False)
        if 0 < later.baseline - earlier.baseline < 3 * max(earlier.size, 1.0)
    ]
    return statistics.median(gaps) if gaps else 12.0


def _order_page(lines: list[_Line], width: float) -> tuple[list[str], int, bool]:
    """Page lines in reading order, the number of columns, and whether that was uncertain."""
    gutter, uncertain = _find_gutter(lines, width)
    if gutter is None:
        ordered = sorted(lines, key=lambda line: (round(line.baseline, 0), line.x0))
        # Keep the file's own order unless it is clearly not top to bottom.
        if sum(a.baseline > b.baseline + 2 for a, b in zip(lines, lines[1:], strict=False)) <= 2:
            ordered = lines
        pitch = _line_pitch(sorted(lines, key=lambda line: line.baseline))
        return _column_text(ordered, pitch), 1, False

    split: list[_Line] = []
    for line in lines:
        split.extend(_split_at(line, gutter))
    split.sort(key=lambda line: (line.y0, line.x0))
    pitch = _line_pitch(sorted((line for line in split if line.x1 <= gutter + 1),
                               key=lambda line: line.baseline))

    output: list[str] = []
    group: list[_Line] = []
    group_is_wide = False

    def by_position(line: _Line) -> tuple[float, float]:
        return line.baseline, line.x0

    def flush() -> None:
        if not group:
            return
        if output and output[-1]:
            output.append("")
        if group_is_wide:
            output.extend(_column_text(sorted(group, key=by_position), pitch))
        else:
            left = sorted((line for line in group if line.x1 <= gutter + 1), key=by_position)
            right = sorted((line for line in group if line.x1 > gutter + 1), key=by_position)
            for column in (left, right):
                if column:
                    output.extend(_column_text(column, pitch))
        group.clear()

    # Full-width lines (titles, abstracts, wide captions) separate bands of two columns.
    for line in split:
        is_wide = line.x0 < gutter - 1 and line.x1 > gutter + 1
        if group and is_wide != group_is_wide:
            flush()
        group_is_wide = is_wide
        group.append(line)
    flush()
    return output, 2, uncertain


def _image_coverage(page: fitz.Page) -> float:
    area = abs(page.rect)
    if not area:
        return 0.0
    covered = 0.0
    try:
        images = page.get_image_info()
    except (RuntimeError, ValueError):
        return 0.0
    for image in images:
        box = fitz.Rect(image["bbox"]) & page.rect
        covered += abs(box)
    return min(covered / area, 1.0)


def _tidy(lines: list[str]) -> str:
    """Join lines into text with at most one blank line in a row."""
    text = "\n".join(line.rstrip() for line in lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip("\n")


def extract_pdf(data: bytes) -> PdfExtraction:
    """Extract text from PDF bytes, in reading order, with per-page facts.

    Raises ``DocumentTooLarge`` (SEC-2) before reading a document with more pages than
    ``MAX_PDF_PAGES``, before laying out a page whose drawing instructions unpack to more
    than ``MAX_PDF_PAGE_BYTES``, and as soon as the text read passes ``MAX_EXTRACTED_CHARS``.
    """
    with fitz.open(stream=data, filetype="pdf") as document:
        if document.page_count > config.MAX_PDF_PAGES:
            raise DocumentTooLarge("pages", config.MAX_PDF_PAGES, document.page_count)
        raw_pages: list[list[_Line]] = []
        widths: list[float] = []
        heights: list[float] = []
        coverage: list[float] = []
        rotated = 0
        characters = 0
        for page in document:
            check_pdf_page_content(document, page)
            lines, page_rotated = _read_lines(page)
            characters += sum(len(span.text) for line in lines for span in line.spans)
            if characters > config.MAX_EXTRACTED_CHARS:
                raise DocumentTooLarge("text", config.MAX_EXTRACTED_CHARS)
            raw_pages.append(lines)
            widths.append(page.rect.width)
            heights.append(page.rect.height)
            coverage.append(_image_coverage(page))
            rotated += page_rotated

    removed = _remove_running_lines(raw_pages, heights) + rotated
    page_lines: list[list[str]] = []
    pages: list[PdfPage] = []
    for number, (lines, width) in enumerate(zip(raw_pages, widths, strict=True), start=1):
        ordered, columns, uncertain = _order_page(lines, width)
        page_lines.append(ordered)
        pages.append(
            PdfPage(
                number=number,
                text="",
                characters=sum(len(line.replace(" ", "")) for line in ordered),
                image_coverage=coverage[number - 1],
                columns=columns,
                column_order_uncertain=uncertain,
            )
        )

    # Words broken across a page break are rejoined too, so join over the whole document.
    all_lines: list[str] = []
    bounds: list[tuple[int, int]] = []
    for ordered in page_lines:
        bounds.append((len(all_lines), len(all_lines) + len(ordered)))
        all_lines.extend(ordered)
    joined = join_hyphenated_lines(all_lines)
    for page, (start, end) in zip(pages, bounds, strict=True):
        page.text = _tidy(joined[start:end])

    # A paragraph that runs on to the next page stays one paragraph.
    text = ""
    for page in pages:
        if not page.text:
            continue
        if text:
            text += "\n\n" if re.search(r"[.!?:]\s*$", text) else "\n"
        text += page.text
    return PdfExtraction(
        text=text,
        pages=pages,
        repeated_lines_removed=removed,
        superscripts_kept=len(re.findall(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+", text)),
    )


def extract_pdf_text(file) -> str:
    """Extract text from a PDF-like uploaded file object."""
    return extract_pdf(file.read()).text
