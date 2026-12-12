"""Hostile uploads: archive bombs, XML entities, huge PDFs and oversized LaTeX (SEC-2).

The xfail tests show inputs the parsers accept today that they should refuse before
reading them in full. The passing tests record safeguards that already hold.
"""

from __future__ import annotations

import io
import os
import signal
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

import pytest

from parsers import extract_document

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Recommended ceiling on extracted text: about 300,000 words, three times a long thesis.
MAX_EXTRACTED_CHARS = 2_000_000


def docx_bytes(text: str = "Hello world.") -> bytes:
    from docx import Document

    buffer = io.BytesIO()
    document = Document()
    document.add_paragraph(text)
    document.save(buffer)
    return buffer.getvalue()


def rebuild_docx(data: bytes, replace=None, add=None, extra_relationship: str = "") -> bytes:
    """Copy a DOCX, changing members with ``replace`` and adding streamed members with ``add``."""
    source = zipfile.ZipFile(io.BytesIO(data))
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for info in source.infolist():
            body = source.read(info.filename)
            if replace and info.filename in replace:
                body = replace[info.filename](body)
            if extra_relationship and info.filename == "word/_rels/document.xml.rels":
                body = body.replace(
                    b"</Relationships>", extra_relationship.encode() + b"</Relationships>"
                )
            archive.writestr(info.filename, body)
        for name, write in (add or {}).items():
            with archive.open(name, "w") as member:
                write(member)
    return output.getvalue()


def zero_bytes(total: int):
    def write(member) -> None:
        chunk = b"\0" * (1 << 20)
        for _ in range(total // len(chunk)):
            member.write(chunk)

    return write


def minimal_pdf(content_stream: bytes) -> bytes:
    """A one-page PDF whose page content is ``content_stream``, Flate-compressed."""
    compressed = zlib.compress(content_stream, 9)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(compressed)
        + compressed
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="SEC-2: DOCX parts are decompressed with no size limit")
def test_docx_zip_bomb_is_refused_before_it_is_decompressed() -> None:
    """A 0.2 MB DOCX whose image part inflates to 120 MB (about 800:1) must be refused.

    python-docx reads every part the package refers to into memory, so at the 25 MB upload
    limit the same trick holds about 19 GB.
    """
    pytest.importorskip("docx")

    def add_png(content_types: bytes) -> bytes:
        if b'Extension="png"' in content_types:
            return content_types
        png = b'<Default Extension="png" ContentType="image/png"/>'
        return content_types.replace(b"<Default ", png + b"<Default ", 1)

    bomb = rebuild_docx(
        docx_bytes(),
        replace={"[Content_Types].xml": add_png},
        add={"word/media/bomb.png": zero_bytes(120 << 20)},
        extra_relationship=(
            '<Relationship Id="rId99" Target="media/bomb.png" Type="http://schemas.'
            'openxmlformats.org/officeDocument/2006/relationships/image"/>'
        ),
    )
    assert len(bomb) < 1_000_000

    with pytest.raises(ValueError):
        extract_document("bomb.docx", bomb)


def _with_doctype(doctype: str, body_text: bytes):
    def change(document_xml: bytes) -> bytes:
        declaration, rest = document_xml.split(b"?>", 1)
        return declaration + b"?>" + doctype.encode() + rest.replace(b"Hello world.", body_text)

    return change


def test_docx_external_entity_is_not_resolved(tmp_path: Path) -> None:
    """An XML external entity pointing at a local file does not pull the file in (XXE)."""
    pytest.importorskip("docx")
    secret = tmp_path / "secret.txt"
    secret.write_text("SERVER-SECRET-MARKER", encoding="utf-8")
    doctype = f'<!DOCTYPE w:document [<!ENTITY xxe SYSTEM "file://{secret}">]>'
    evil = rebuild_docx(
        docx_bytes(),
        replace={"word/document.xml": _with_doctype(doctype, b"start &xxe; end")},
    )

    try:
        text, _ = extract_document("evil.docx", evil)
    except Exception:  # a parser that refuses the DTD outright is also safe
        return
    assert "SERVER-SECRET-MARKER" not in text


def test_docx_entity_expansion_is_not_performed() -> None:
    """A "billion laughs" DTD is refused or left unexpanded, and quickly."""
    pytest.importorskip("docx")
    entities = ['<!ENTITY a "aaaaaaaaaa">'] + [
        f'<!ENTITY {name} "{("&" + previous + ";") * 10}">'
        for previous, name in zip("abcdefgh", "bcdefghi", strict=True)
    ]
    doctype = "<!DOCTYPE w:document [" + "".join(entities) + "]>"
    evil = rebuild_docx(
        docx_bytes(), replace={"word/document.xml": _with_doctype(doctype, b"x &i; y")}
    )

    start = time.perf_counter()
    try:
        text, _ = extract_document("laughs.docx", evil)
    except Exception:
        text = ""
    assert time.perf_counter() - start < 5
    assert len(text) < 10_000


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------


@pytest.mark.xfail(strict=True, reason="SEC-2: no limit on the number of PDF pages")
def test_pdf_with_thousands_of_pages_is_refused() -> None:
    """3,000 empty pages fit in about 20 kB; every page is still opened and read."""
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    for _ in range(3_000):
        document.new_page(width=10, height=10)
    data = document.tobytes(garbage=3, deflate=True)
    assert len(data) < 100_000

    with pytest.raises(ValueError):
        extract_document("pages.pdf", data)


@pytest.mark.xfail(strict=True, reason="SEC-2: extracted PDF text is not bounded")
def test_pdf_flate_bomb_text_is_bounded() -> None:
    """A page stream that inflates to 2.6 million characters from a 6 kB file.

    The review found 50 million characters from a 113 kB file in 27 s; a 25 MB upload
    scales that to about 11 GB.
    """
    pytest.importorskip("fitz")
    line = b"BT /F1 1 Tf 0 0 Td (" + b"a" * 1000 + b") Tj ET\n"
    data = minimal_pdf(line * 2_600)
    assert len(data) < 50_000

    try:
        text, _ = extract_document("bomb.pdf", data)
    except ValueError:
        return
    assert len(text) <= MAX_EXTRACTED_CHARS


# ---------------------------------------------------------------------------
# LaTeX
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not hasattr(signal, "setitimer"), reason="needs SIGALRM (Unix only)")
@pytest.mark.xfail(strict=True, reason="SEC-2: an oversized .tex goes to the LaTeX converter")
def test_oversized_latex_is_refused_quickly() -> None:
    """A 6 MB .tex file (far beyond any manuscript) should be refused before conversion.

    pylatexenc runs at about 6 s per MB of ordinary LaTeX, so a 25 MB upload costs minutes
    of CPU for one visitor.
    """
    pytest.importorskip("pylatexenc")
    sentence = b"\\section{Results}\nThe flux $F_s$ grows with range \\cite{smith2020}. "
    data = sentence * (6_000_000 // len(sentence))

    def on_alarm(_signum, _frame):
        raise TimeoutError("still converting after 2 s")

    previous = signal.signal(signal.SIGALRM, on_alarm)
    signal.setitimer(signal.ITIMER_REAL, 2.0)
    try:
        with pytest.raises(ValueError):
            extract_document("huge.tex", data)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.xfail(
    strict=True,
    reason="SEC-2: the macro expansion cap is checked only after a whole pass",
)
def test_macro_expansion_stays_within_its_cap() -> None:
    """Applies once the manuscripts workstream adds ``expand_text_macros``; skipped before.

    A 300-character macro used 100,000 times gives 30 MB in one pass, six times the cap of
    5,000,000 characters. A 25 MB upload would give about 3.75 GB.
    """
    from parsers import tex_parser

    expand = getattr(tex_parser, "expand_text_macros", None)
    if expand is None:
        pytest.skip("macro expansion is not in this branch")
    cap = getattr(tex_parser, "_MAX_EXPANDED_LENGTH", 5_000_000)

    try:
        expanded, _count = expand("\\x " * 100_000, {"x": "y" * 300})
    except ValueError:
        return  # refusing the document is also acceptable
    assert len(expanded) <= cap


def test_latex_input_commands_do_not_read_server_files(tmp_path: Path) -> None:
    """\\input and similar commands are treated as text; no file is opened."""
    pytest.importorskip("pylatexenc")
    secret = tmp_path / "secret.tex"
    secret.write_text("SERVER-SECRET-MARKER", encoding="utf-8")
    source = (
        f"\\input{{{secret}}} \\include{{{secret}}} \\verbatiminput{{{secret}}} "
        f"\\lstinputlisting{{{secret}}} \\includegraphics{{{secret}}}"
    ).encode()

    display, check = extract_document("paper.tex", source)

    assert "SERVER-SECRET-MARKER" not in display + check


# ---------------------------------------------------------------------------
# Upload limits and temporary files
# ---------------------------------------------------------------------------


def test_streamlit_upload_limit_is_set() -> None:
    config = (PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    values = [
        int(line.split("=", 1)[1])
        for line in config.splitlines()
        if line.strip().startswith("maxUploadSize")
    ]
    assert values and 0 < values[0] <= 25


def test_processing_writes_no_temporary_files(tmp_path: Path, monkeypatch) -> None:
    """Extraction and every export run in memory: nothing lands in the temp or working folder."""
    pytest.importorskip("docx")
    pytest.importorskip("fitz")
    pytest.importorskip("reportlab")
    from feedback.citation_checker import analyse_citations
    from feedback.findings import build_findings
    from feedback.rewrite import RewriteItem
    from reports.docx_generator import generate_tracked_changes_docx
    from reports.pdf_generator import generate_clean_rewrite_pdf, generate_report_pdf
    from reports.report_generator import generate_markdown_report

    temp_dir = tmp_path / "temp"
    work_dir = tmp_path / "work"
    temp_dir.mkdir()
    work_dir.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp_dir))
    monkeypatch.setenv("TMPDIR", str(temp_dir))
    monkeypatch.chdir(work_dir)

    line = b"BT /F1 12 Tf 72 700 Td (A sentence about results [1].) Tj ET\n"
    uploads = {
        "paper.pdf": minimal_pdf(line),
        "paper.docx": docx_bytes("A sentence about results [1]."),
        "paper.tex": b"\\section{Intro} A sentence about results \\cite{a}.",
    }
    texts = [extract_document(name, data) for name, data in uploads.items()]
    raw, check = texts[-1]
    report = analyse_citations(check)
    findings = build_findings(raw, report)
    generate_report_pdf("paper.tex", findings, report.summary, raw)
    generate_markdown_report("paper.tex", findings, report.summary, raw)
    generate_clean_rewrite_pdf(raw, title="paper.tex")
    generate_tracked_changes_docx("paper.tex", [RewriteItem("a b c", "a d c")], [True])
    assert all(display.strip() for display, _ in texts)

    assert os.listdir(temp_dir) == []
    assert os.listdir(work_dir) == []
