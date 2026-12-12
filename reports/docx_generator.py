"""Word export with the rewrite recorded as tracked changes."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from io import BytesIO

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm

from feedback.rewrite import EQUATION_MARKER, RewriteItem
from utils.diff_utils import word_diff

# Characters XML 1.0 does not allow: most control characters, lone surrogates, U+FFFE and U+FFFF.
_XML_ILLEGAL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")


def xml_safe(text: str) -> str:
    """Text Word can store: control characters become spaces, other illegal characters go."""
    return _XML_ILLEGAL_RE.sub(lambda match: " " if match.group() < " " else "", text)


def _run(text: str, deleted: bool = False):
    """A run of text; deleted text uses ``w:delText`` as Word requires."""
    run = OxmlElement("w:r")
    node = OxmlElement("w:delText" if deleted else "w:t")
    node.set(qn("xml:space"), "preserve")
    node.text = xml_safe(text)
    run.append(node)
    return run


def _revision(tag: str, revision_id: int, author: str, date: str, text: str):
    """A ``w:ins`` or ``w:del`` revision wrapping one run."""
    revision = OxmlElement(tag)
    revision.set(qn("w:id"), str(revision_id))
    revision.set(qn("w:author"), author)
    revision.set(qn("w:date"), date)
    revision.append(_run(text, deleted=tag == "w:del"))
    return revision


def generate_tracked_changes_docx(
    title: str,
    items: list[RewriteItem],
    accepted: list[bool],
    author: str = "ScholarFix",
) -> bytes:
    """Build a Word document of the section with suggestions as tracked changes.

    Paragraphs whose rewrite was accepted carry the changes as Word revisions
    (``w:ins`` and ``w:del``, each with an author and a date), which the author
    can accept or reject in Word. Paragraphs kept as written appear as plain text.
    The page is A4.
    """
    document = Document()
    for section in document.sections:
        section.page_width, section.page_height = Mm(210), Mm(297)
    document.add_heading(xml_safe(title), level=1)
    document.add_paragraph(
        "Suggested changes are recorded as tracked changes. "
        "In Word, use Review > Accept or Reject to go through them."
    ).runs[0].italic = True
    if any(EQUATION_MARKER in item.original for item in items):
        document.add_paragraph(
            f"{EQUATION_MARKER} marks where your file has an equation. Equations are not "
            "copied into this document, so copy the changed sentences into your own file "
            "rather than replacing it with this one."
        ).runs[0].italic = True

    date = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    revision_id = 0
    for item, use_rewrite in zip(items, accepted, strict=True):
        paragraph = document.add_paragraph()._p
        original = xml_safe(item.original)
        if not (use_rewrite and item.changed):
            paragraph.append(_run(" ".join(original.split())))
            continue

        segments = word_diff(original, xml_safe(item.rewrite))
        for index, (operation, text) in enumerate(segments):
            if index < len(segments) - 1:
                text += " "
            if operation == "equal":
                paragraph.append(_run(text))
                continue
            revision_id += 1
            tag = "w:del" if operation == "delete" else "w:ins"
            paragraph.append(_revision(tag, revision_id, author, date, text))

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
