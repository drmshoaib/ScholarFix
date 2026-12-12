"""DOCX text extraction.

python-docx's ``paragraph.text`` skips equations, footnotes, text boxes and
content controls, and flattens superscript citation markers into the word
before them ("previously1,2"). This module walks the document XML instead:

- paragraphs, tables and content controls are read in document order, with
  each Word paragraph and each table row as its own paragraph of text;
- equations (Office Math) become ``EQUATION_PLACEHOLDER`` so that a sentence
  containing one still reads as a sentence;
- superscript digits become Unicode superscripts (``m²``, ``¹,²``);
- footnotes and endnotes follow the paragraph that refers to them;
- deleted tracked changes and field codes are left out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from docx import Document
from lxml import etree

from parsers.limits import check_docx_archive
from parsers.text_cleanup import normalise_characters, to_superscript

EQUATION_PLACEHOLDER = "[equation]"

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_FOOTNOTES_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes"
_ENDNOTES_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/endnotes"


def _w(tag: str) -> str:
    return f"{{{_W}}}{tag}"


_SKIPPED = {
    _w("del"),
    _w("moveFrom"),
    _w("delText"),
    _w("instrText"),
    _w("pPr"),
    _w("rPr"),
    _w("commentReference"),
    _w("annotationRef"),
    _w("footnoteRef"),
    _w("endnoteRef"),
    _w("fldChar"),
    _w("sectPr"),
    f"{{{_MC}}}Fallback",
}
_MATH = {f"{{{_M}}}oMath", f"{{{_M}}}oMathPara"}


@dataclass
class DocxExtraction:
    """Text of a Word file and counts of the parts that need special handling."""

    text: str
    paragraphs: int = 0
    tables: int = 0
    equations: int = 0
    footnotes: int = 0
    endnotes: int = 0


class _Reader:
    def __init__(self, footnotes: dict[str, etree._Element], endnotes: dict[str, etree._Element]):
        self.footnotes = footnotes
        self.endnotes = endnotes
        self.blocks: list[str] = []
        self.equations = 0
        self.tables = 0
        self.paragraphs = 0
        self.notes_used = {"Footnote": 0, "Endnote": 0}

    # Inline content ---------------------------------------------------------

    def _inline(self, element, out: list[str], notes: list[tuple[str, str]], extra: list) -> None:
        tag = element.tag
        if not isinstance(tag, str) or tag in _SKIPPED:
            return
        if tag in _MATH:
            self.equations += 1
            out.append(f" {EQUATION_PLACEHOLDER} ")
            return
        if tag == _w("r"):
            self._run(element, out, notes, extra)
            return
        if tag == _w("txbxContent"):
            # A text box: its paragraphs follow the paragraph that anchors it.
            for child in element:
                extra.append(child)
            return
        for child in element:
            self._inline(child, out, notes, extra)

    def _run(self, run, out: list[str], notes: list[tuple[str, str]], extra: list) -> None:
        align = run.find(f"{_w('rPr')}/{_w('vertAlign')}")
        superscript = align is not None and align.get(_w("val")) == "superscript"
        pieces: list[str] = []
        for child in run:
            tag = child.tag
            if tag == _w("t"):
                pieces.append(child.text or "")
            elif tag == _w("tab"):
                pieces.append("\t")
            elif tag in (_w("br"), _w("cr")):
                pieces.append("\n")  # as python-docx's paragraph.text gives it
            elif tag == _w("noBreakHyphen"):
                pieces.append("-")
            elif tag == _w("footnoteReference"):
                notes.append(("Footnote", child.get(_w("id"), "")))
            elif tag == _w("endnoteReference"):
                notes.append(("Endnote", child.get(_w("id"), "")))
            elif tag not in _SKIPPED and isinstance(tag, str):
                self._inline(child, pieces, notes, extra)
        text = normalise_characters("".join(pieces))
        if superscript:
            text = to_superscript(text) or text
        out.append(text)

    def _paragraph_text(self, paragraph) -> tuple[str, list[tuple[str, str]], list]:
        out: list[str] = []
        notes: list[tuple[str, str]] = []
        extra: list = []
        for child in paragraph:
            self._inline(child, out, notes, extra)
        text = re.sub(r"[ \t]{2,}", " ", "".join(out))
        text = re.sub(r"[ \t]*\n[ \t]*", "\n", text).strip()
        return text, notes, extra

    # Block content ----------------------------------------------------------

    def paragraph(self, paragraph) -> None:
        text, notes, extra = self._paragraph_text(paragraph)
        if text:
            self.blocks.append(text)
            self.paragraphs += 1
        for child in extra:
            self.block(child)
        for kind, note_id in notes:
            source = self.footnotes if kind == "Footnote" else self.endnotes
            note = source.get(note_id)
            if note is None:
                continue
            body = " ".join(
                part for part in (self._paragraph_text(p)[0] for p in note.iter(_w("p"))) if part
            )
            if body:
                self.notes_used[kind] += 1
                self.blocks.append(f"{kind} {self.notes_used[kind]}: {body}")

    def table(self, table) -> None:
        self.tables += 1
        for row in table.iter(_w("tr")):
            cells = []
            for cell in row.findall(_w("tc")):
                parts = [self._paragraph_text(p)[0] for p in cell.iter(_w("p"))]
                cells.append(" ".join(part for part in parts if part))
            line = " | ".join(cell for cell in cells if cell)
            if line:
                self.blocks.append(line)

    def block(self, element) -> None:
        tag = element.tag
        if tag == _w("p"):
            self.paragraph(element)
        elif tag == _w("tbl"):
            self.table(element)
        elif tag in _SKIPPED or not isinstance(tag, str):
            return
        else:  # content controls, custom XML and other containers
            for child in element:
                self.block(child)


def _notes(document, reltype: str, tag: str) -> dict[str, etree._Element]:
    """Footnotes or endnotes by id, leaving out Word's separator notes."""
    for rel in document.part.rels.values():
        if rel.reltype != reltype or rel.is_external:
            continue
        part = rel.target_part
        element = getattr(part, "element", None)
        if element is None:
            try:
                element = etree.fromstring(part.blob)
            except etree.XMLSyntaxError:
                return {}
        return {
            note.get(_w("id"), ""): note
            for note in element.iter(_w(tag))
            if note.get(_w("type")) in (None, "normal")
        }
    return {}


def extract_docx(file) -> DocxExtraction:
    """Extract the text of a DOCX-like uploaded file object.

    The archive's sizes are checked before python-docx reads it, because python-docx loads
    every part into memory (SEC-2); ``DocumentTooLarge`` is raised for a file over the limit.
    """
    data = file.read() if hasattr(file, "read") else Path(file).read_bytes()
    check_docx_archive(data)
    document = Document(BytesIO(data))
    reader = _Reader(
        _notes(document, _FOOTNOTES_REL, "footnote"),
        _notes(document, _ENDNOTES_REL, "endnote"),
    )
    for child in document.element.body:
        reader.block(child)
    return DocxExtraction(
        text="\n\n".join(reader.blocks),
        paragraphs=reader.paragraphs,
        tables=reader.tables,
        equations=reader.equations,
        footnotes=reader.notes_used["Footnote"],
        endnotes=reader.notes_used["Endnote"],
    )


def extract_docx_text(file) -> str:
    """Extract text from a DOCX-like uploaded file object."""
    return extract_docx(file).text
