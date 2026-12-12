"""PDF export helpers for ScholarFix reports."""

from __future__ import annotations

import importlib.util
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    HRFlowable,
    Image,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

from config import ASSETS_DIR
from feedback.findings import SEVERITIES, SEVERITY_LABELS, Finding


def _add_page_number(canvas, doc) -> None:
    """Draw a simple page number in the footer."""
    page_text = f"{doc.page}"
    canvas.setFont("Times-Roman", 10)
    canvas.drawRightString(A4[0] - 72, 40, page_text)


_SEVERITY_COLOURS = {"high": "#b42318", "medium": "#b54708", "low": "#1f4e79"}


def generate_report_pdf(
    document_name: str,
    findings: list[Finding],
    summary_lines: list[str] | None = None,
    rewritten_text: str | None = None,
) -> bytes:
    """Generate the manuscript report as a PDF and return its bytes."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=60,
        leftMargin=60,
        topMargin=60,
        bottomMargin=60,
        title=f"ScholarFix report: {document_name}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("ReportTitle", parent=styles["Heading1"], fontSize=18)
    meta_style = ParagraphStyle(
        "Meta", parent=styles["Normal"], fontSize=10, textColor=colors.grey, leading=14
    )
    body_style = ParagraphStyle("Body", parent=styles["Normal"], fontSize=10.5, leading=15)
    finding_style = ParagraphStyle(
        "FindingTitle", parent=styles["Heading3"], fontSize=11.5, spaceBefore=10, spaceAfter=3
    )
    quote_style = ParagraphStyle(
        "Quote",
        parent=body_style,
        fontName="Helvetica-Oblique",
        textColor=colors.HexColor("#475467"),
        leftIndent=14,
        spaceBefore=4,
        spaceAfter=4,
    )

    elements = []
    logo_path = ASSETS_DIR / "logo.png"
    if logo_path.exists():
        try:
            elements.extend(
                [Image(str(logo_path), width=0.9 * inch, height=0.9 * inch), Spacer(1, 0.15 * inch)]
            )
        except Exception:
            pass

    elements.append(Paragraph("Manuscript report", title_style))
    elements.append(
        Paragraph(
            f"<b>Document:</b> {escape(document_name)}<br/>"
            f"<b>Date:</b> {escape(datetime.now().strftime('%d %B %Y'))}",
            meta_style,
        )
    )
    elements.append(Spacer(1, 0.1 * inch))
    elements.append(HRFlowable(width="100%", thickness=1, color=colors.lightgrey))

    counts = [
        f"{SEVERITY_LABELS[severity]}: "
        f"<b>{sum(finding.severity == severity for finding in findings)}</b>"
        for severity in SEVERITIES
    ]
    elements.append(Spacer(1, 0.12 * inch))
    elements.append(Paragraph(" &nbsp;|&nbsp; ".join(counts), body_style))

    if summary_lines:
        bullets = [ListItem(Paragraph(escape(line), body_style)) for line in summary_lines]
        elements.append(Spacer(1, 0.08 * inch))
        elements.append(ListFlowable(bullets, bulletType="bullet", leftIndent=14))

    if not findings:
        elements.append(Spacer(1, 0.2 * inch))
        elements.append(Paragraph("No issues were found by the automated checks.", body_style))

    for severity in SEVERITIES:
        group = [finding for finding in findings if finding.severity == severity]
        if not group:
            continue
        section_style = ParagraphStyle(
            f"Section-{severity}",
            parent=styles["Heading2"],
            fontSize=14,
            spaceBefore=18,
            spaceAfter=4,
            textColor=colors.HexColor(_SEVERITY_COLOURS[severity]),
        )
        elements.append(Paragraph(f"{SEVERITY_LABELS[severity]} ({len(group)})", section_style))
        for finding in group:
            elements.append(
                Paragraph(
                    f"{escape(finding.title)} "
                    f"<font size='9' color='#667085'>{escape(finding.category)}</font>",
                    finding_style,
                )
            )
            if finding.detail:
                elements.append(Paragraph(escape(finding.detail), body_style))
            for quote in finding.quotes:
                location = f" ({escape(quote.location)})" if quote.location else ""
                elements.append(
                    Paragraph(f"\u201c{escape(quote.text)}\u201d{location}", quote_style)
                )
            if finding.suggestion:
                elements.append(
                    Paragraph(f"<b>What to do:</b> {escape(finding.suggestion)}", body_style)
                )

    if rewritten_text:
        elements.append(
            Paragraph(
                "Suggested rewrite",
                ParagraphStyle(
                    "RewriteHead", parent=styles["Heading2"], fontSize=14, spaceBefore=18
                ),
            )
        )
        for paragraph in rewritten_text.split("\n"):
            if paragraph.strip():
                elements.append(Paragraph(escape(paragraph.strip()), body_style))
                elements.append(Spacer(1, 0.1 * inch))

    elements.append(Spacer(1, 0.3 * inch))
    elements.append(HRFlowable(width="100%", thickness=0.5, color=colors.lightgrey))
    elements.append(Spacer(1, 0.1 * inch))
    elements.append(
        Paragraph(
            "These checks are automated and do not replace a careful read. "
            "Review every suggestion before using it. Generated by ScholarFix.",
            meta_style,
        )
    )

    doc.build(elements, onFirstPage=_add_page_number, onLaterPages=_add_page_number)
    return buffer.getvalue()


# Serif TrueType fonts that cover Latin Extended, Greek and common mathematical symbols, as
# (regular, bold, italic) file names, looked for in each folder in turn. The built-in Times
# font covers Western European letters only, so names such as Łukasiewicz or Erdős would lose
# letters. A font placed in assets/fonts is used first.
_SERIF_FONT_FILES = (
    ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSerif-Italic.ttf"),
    ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf", "LiberationSerif-Italic.ttf"),
    ("NotoSerif-Regular.ttf", "NotoSerif-Bold.ttf", "NotoSerif-Italic.ttf"),
    ("Times New Roman.ttf", "Times New Roman Bold.ttf", "Times New Roman Italic.ttf"),
)
_BUILT_IN_SERIF = ("Times-Roman", "Times-Bold", "Times-Italic")


def _font_folders() -> list[Path]:
    folders = [ASSETS_DIR / "fonts"]
    matplotlib = importlib.util.find_spec("matplotlib")
    if matplotlib and matplotlib.origin:
        folders.append(Path(matplotlib.origin).parent / "mpl-data" / "fonts" / "ttf")
    folders += [
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/dejavu"),
        Path("/usr/share/fonts/truetype/liberation"),
        Path("/usr/share/fonts/truetype/noto"),
        Path("/System/Library/Fonts/Supplemental"),
    ]
    return folders


@lru_cache(maxsize=1)
def unicode_serif_fonts() -> tuple[str, str, str]:
    """Register a Unicode serif font and return its (regular, bold, italic) names.

    Falls back to the built-in Times fonts when no suitable font file is found.
    """
    for folder in _font_folders():
        for files in _SERIF_FONT_FILES:
            paths = [folder / name for name in files]
            if not paths[0].is_file():
                continue
            names = []
            for style, path in zip(("Regular", "Bold", "Italic"), paths, strict=True):
                source = path if path.is_file() else paths[0]
                name = f"ScholarFixSerif-{style}"
                try:
                    pdfmetrics.registerFont(TTFont(name, str(source)))
                except Exception:
                    break
                names.append(name)
            if len(names) == 3:
                return names[0], names[1], names[2]
    return _BUILT_IN_SERIF


def generate_clean_rewrite_pdf(
    rewritten_text: str,
    title: str = "ScholarFix Clean Academic Draft",
) -> bytes:
    """Generate a clean academic rewrite PDF and return its bytes.

    Uses a Unicode serif font when one is available, so Greek letters, mathematical symbols
    and accented names come through.
    """
    regular_font, bold_font, italic_font = unicode_serif_fonts()
    buffer = BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=72,
        leftMargin=72,
        topMargin=72,
        bottomMargin=72,
    )

    elements = []
    styles = getSampleStyleSheet()

    title_style = styles["Heading1"]
    title_style.fontName = bold_font
    title_style.fontSize = 18
    title_style.spaceAfter = 18

    body_style = ParagraphStyle(
        name="AcademicBody",
        parent=styles["Normal"],
        fontName=regular_font,
        fontSize=12,
        leading=16,
        spaceAfter=12,
    )

    meta_style = ParagraphStyle(
        name="MetaStyle",
        parent=styles["Normal"],
        fontName=italic_font,
        fontSize=10,
        textColor=colors.grey,
        spaceAfter=12,
    )

    elements.append(Paragraph(escape(title), title_style))
    elements.append(HRFlowable(width="100%", thickness=1, color=colors.grey))
    elements.append(Spacer(1, 0.3 * inch))

    now = datetime.now().strftime("%d %B %Y")
    elements.append(Paragraph(f"Generated by ScholarFix on {escape(now)}", meta_style))
    elements.append(Spacer(1, 0.4 * inch))

    for paragraph in rewritten_text.split("\n"):
        if paragraph.strip():
            elements.append(Paragraph(escape(paragraph.strip()), body_style))
            elements.append(Spacer(1, 0.2 * inch))

    doc.build(elements, onFirstPage=_add_page_number, onLaterPages=_add_page_number)
    return buffer.getvalue()

