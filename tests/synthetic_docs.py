"""Builders for synthetic test documents.

Every document here is invented for the tests: no text comes from a real
paper. PDFs are drawn with reportlab or PyMuPDF and Word files with
python-docx, so the tests need no binary fixtures.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"

LEFT_PARAGRAPHS = [
    "Estuaries mix fresh river water with salt water from the sea, and the rate of "
    "vertical mixing sets how long nutrients stay near the surface.",
    "We calibrate a two-layer box model against salinity profiles and report the "
    "posterior distribution of the mixing time for each season of the year.",
]
RIGHT_PARAGRAPHS = [
    "The right column continues the argument with a description of the observations, "
    "which were collected every two weeks at three stations along the channel.",
    "Each profile was averaged into two layers before the model was fitted, and "
    "profiles collected during storms were kept in the analysis.",
]


def _wrap(text: str, width: float, font: str, size: float) -> list[str]:
    """Greedy line wrapping with reportlab font metrics."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if stringWidth(candidate, font, size) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def two_column_pdf(pages: int = 3) -> bytes:
    """A two-column article with a full-width title and abstract on page one.

    Every page has a running header, a page number and two columns of text.
    Page one also has a rotated margin stamp, a superscript citation and a
    word hyphenated across a line break.
    """
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    margin, gutter = 50.0, 20.0
    column_width = (width - 2 * margin - gutter) / 2
    right_x = margin + column_width + gutter

    for number in range(1, pages + 1):
        pdf.setFont("Helvetica", 8)
        pdf.drawString(margin, height - 30, "Journal of Synthetic Estuaries 12 (2026) 101-120")
        pdf.drawCentredString(width / 2, 25, str(number))
        y = height - 70
        if number == 1:
            pdf.saveState()
            pdf.translate(20, 300)
            pdf.rotate(90)
            pdf.setFont("Helvetica", 9)
            pdf.drawString(0, 0, "preprint:2601.00001v1 [physics.ao-ph] 1 Jan 2026")
            pdf.restoreState()
            pdf.setFont("Helvetica-Bold", 14)
            pdf.drawString(margin, y, "Mixing times in a synthetic estuary")
            y -= 24
            pdf.setFont("Helvetica", 10)
            abstract = (
                "Abstract. We estimate vertical mixing times in a stratified estuary with a "
                "reduced box model and find that mixing is about three times faster in winter "
                "than in summer, with the difference driven by storms."
            )
            for line in _wrap(abstract, width - 2 * margin, "Helvetica", 10):
                pdf.drawString(margin, y, line)
                y -= 13
            y -= 12

        pdf.setFont("Helvetica", 10)
        top = y
        for column_x, paragraphs in ((margin, LEFT_PARAGRAPHS), (right_x, RIGHT_PARAGRAPHS)):
            y = top
            rotated = paragraphs[number % 2 :] + paragraphs[: number % 2]
            for index, paragraph in enumerate(rotated * 4):
                text = f"Part {index + 1} of page {number}. {paragraph}"
                for line in _wrap(text, column_width, "Helvetica", 10):
                    pdf.drawString(column_x, y, line)
                    y -= 13
                y -= 6
        if number == 1:
            # A superscript citation and a hyphenated word at the foot of the left column.
            y = min(y, 140)
            pdf.drawString(margin, y, "as reported previously")
            pdf.setFont("Helvetica", 6)
            pdf.drawString(margin + 104, y + 4, "1,2")
            pdf.setFont("Helvetica", 10)
            pdf.drawString(margin, y - 13, "and the measure-")
            pdf.drawString(margin, y - 26, "ments were repeated.")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def image_only_pdf(pages: int = 2) -> bytes:
    """A PDF whose pages are images with no text layer, like a scan."""
    import fitz

    document = fitz.open()
    for _ in range(pages):
        page = document.new_page()
        pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 80), False)
        pixmap.set_rect(pixmap.irect, (235, 235, 235))
        page.insert_image(page.rect, pixmap=pixmap)
    data = document.tobytes()
    document.close()
    return data


def _math(text: str):
    from lxml import etree

    element = etree.SubElement(etree.Element("root"), f"{{{M_NS}}}oMath")
    run = etree.SubElement(element, f"{{{M_NS}}}r")
    etree.SubElement(run, f"{{{M_NS}}}t").text = text
    return element


def _superscript_run(paragraph, text: str) -> None:
    run = paragraph.add_run(text)
    run.font.superscript = True


def docx_with_features() -> bytes:
    """A Word file with an equation, a table, superscripts, a footnote and a deletion."""
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from lxml import etree

    document = Document()
    document.add_heading("Abstract", level=1)
    document.add_paragraph("We study mixing in estuaries.")
    document.add_heading("1 Introduction", level=1)

    paragraph = document.add_paragraph("Mixing was measured before")
    _superscript_run(paragraph, "1,2")
    paragraph.add_run(" over an area of 4 m")
    _superscript_run(paragraph, "2")
    paragraph.add_run(", where ")
    paragraph._p.append(_math("τ"))
    paragraph.add_run(" is the mixing time.")
    # A footnote reference at the end of the paragraph.
    run = OxmlElement("w:r")
    reference = OxmlElement("w:footnoteReference")
    reference.set(qn("w:id"), "1")
    run.append(reference)
    paragraph._p.append(run)

    display = document.add_paragraph()
    math_paragraph = etree.SubElement(display._p, f"{{{M_NS}}}oMathPara")
    math_paragraph.append(_math("V dS/dt = Q(S0 − S)"))
    display.add_run("\t(1)")

    deleted = document.add_paragraph("Kept text.")
    deletion = OxmlElement("w:del")
    deleted_run = OxmlElement("w:r")
    deleted_text = OxmlElement("w:delText")
    deleted_text.text = " Deleted words."
    deleted_run.append(deleted_text)
    deletion.append(deleted_run)
    deleted._p.append(deletion)

    table = document.add_table(rows=2, cols=3)
    for row, values in zip(table.rows, (("Site", "Salinity", "Depth"), ("A", "31.2", "12")),
                           strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value

    document.add_heading("References", level=1)
    document.add_paragraph("[1] A. Author, A first synthetic paper, 2020.")
    document.add_paragraph("[2] B. Author, A second synthetic paper, 2021.")

    footnotes_xml = (
        f'<w:footnotes xmlns:w="{W_NS}">'
        '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p>'
        "</w:footnote>"
        '<w:footnote w:id="1"><w:p><w:r><w:t>Measured at high tide.</w:t></w:r></w:p>'
        "</w:footnote></w:footnotes>"
    ).encode()
    part = Part(
        PackURI("/word/footnotes.xml"),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
        footnotes_xml,
        document.part.package,
    )
    document.part.relate_to(part, RELATIONSHIP_TYPE.FOOTNOTES)

    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def docx_from_paragraphs(paragraphs: list[str]) -> bytes:
    """A plain Word file with one paragraph per item."""
    from docx import Document

    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def large_manuscript(pages: int = 60, words_per_page: int = 500) -> str:
    """Plain text of a long numeric-style manuscript with figures, tables and references."""
    sentences = [
        "The two-layer model reproduces the seasonal cycle of salinity at every station [{n}].",
        "Mixing is faster in winter, when storms break down the stratification (see Fig. {f}).",
        "Table {t} lists the posterior means and their 95% credible intervals.",
        "The posterior for the mixing time is unimodal and narrower in summer than in winter.",
        "We discard the first 5000 iterations of each chain and thin the remainder by ten.",
        "Observations were made every two weeks at three stations along the channel [{n}, {m}].",
    ]
    references = 80
    figures = max(pages // 6, 2)
    tables = max(pages // 10, 2)
    lines = ["A long synthetic manuscript", "", "Abstract", "We study mixing in estuaries.", ""]
    words = 0
    target = pages * words_per_page
    index = 0
    section = 1
    while words < target:
        if index % 40 == 0:
            lines += ["", f"{section} Section {section}", ""]
            section += 1
        sentence = sentences[index % len(sentences)].format(
            n=index % references + 1,
            m=(index + 7) % references + 1,
            f=index % figures + 1,
            t=index % tables + 1,
        )
        lines.append(sentence)
        words += len(sentence.split())
        index += 1
        if index % 8 == 0:
            lines.append("")
    for figure in range(1, figures + 1):
        lines += ["", f"Figure {figure}. Posterior distributions for season {figure}.", ""]
    for table in range(1, tables + 1):
        lines += ["", f"Table {table}. Posterior means for model {table}.", ""]
    lines += ["", "References"]
    lines += [
        f"[{n}] A. Author{n}, B. Coauthor, A synthetic study number {n}, J. Synth. Res. "
        f"{n % 40 + 1} ({1990 + n % 30}) {n}-{n + 9}. doi:10.5555/synth.{n:04d}"
        for n in range(1, references + 1)
    ]
    return "\n".join(lines) + "\n"


def large_pdf(text: str, lines_per_page: int = 55) -> bytes:
    """Draw plain text onto as many single-column pages as it needs."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buffer = BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    wrapped: list[str] = []
    for paragraph in text.split("\n"):
        wrapped.extend(_wrap(paragraph, width - 120, "Helvetica", 10) or [""])
    for start in range(0, len(wrapped), lines_per_page):
        pdf.setFont("Helvetica", 10)
        y = height - 60
        for line in wrapped[start : start + lines_per_page]:
            pdf.drawString(60, y, line)
            y -= 13
        pdf.setFont("Helvetica", 8)
        pdf.drawCentredString(width / 2, 25, str(start // lines_per_page + 1))
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()
