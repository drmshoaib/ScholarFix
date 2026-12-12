"""Tests that open the Word and PDF exports of a rewrite and check what is inside.

The Word file is unzipped and every part parsed, so these tests check the package and the
revision markup directly. They cannot show how Word renders the file; that check is manual.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from io import BytesIO
from pathlib import PurePosixPath

import pytest

pytest.importorskip("openai")
pytest.importorskip("docx")
etree = pytest.importorskip("lxml.etree")

from feedback.rewrite import RewriteItem  # noqa: E402
from reports.docx_generator import generate_tracked_changes_docx  # noqa: E402

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS = {"w": W}
REQUIRED_PARTS = {
    "[Content_Types].xml",
    "_rels/.rels",
    "word/document.xml",
    "word/_rels/document.xml.rels",
    "word/styles.xml",
    "word/settings.xml",
}
ISO_DATE_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

SPECIAL = (
    "For α ≤ 0.05 and Δx → 0, Schrödinger’s ψ gives ∑ᵢ xᵢ² ± 2σ in 10 µm cells at 25 °C "
    "(Łukasiewicz and Erdős, 1999; naïve Ångström 中文)."
)
SPECIAL_REWRITE = (
    "For α ≤ 0.05 and Δx → 0, the ψ of Schrödinger’s equation gives ∑ᵢ xᵢ² ± 2σ in 10 µm "
    "cells at 25 °C (Łukasiewicz and Erdős, 1999; naïve Ångström 中文)."
)
KEPT = "Not rewritten [2] because of a number."
ITEMS = [
    RewriteItem("The quick brown fox jumps over the dog.", "The slow brown fox leaps over it."),
    RewriteItem("Declined paragraph stays as it is.", "Declined paragraph changes a lot."),
    RewriteItem("Unchanged \x0bparagraph with a tab.", "Unchanged \x0bparagraph with a tab."),
    RewriteItem(SPECIAL, SPECIAL_REWRITE),
    RewriteItem(KEPT, KEPT, failure="number"),
]
ACCEPTED = [True, False, False, True, False]


@pytest.fixture(scope="module")
def package() -> dict[str, bytes]:
    data = generate_tracked_changes_docx("Paper: Introduction ∂", ITEMS, ACCEPTED)
    with zipfile.ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.fixture(scope="module")
def body(package: dict[str, bytes]):
    return etree.fromstring(package["word/document.xml"]).find("w:body", NS)


def paragraphs(body) -> list:
    return body.findall("w:p", NS)


def text_of(paragraph, view: str) -> str:
    """Paragraph text with every revision accepted (``view="accept"``) or rejected."""
    keep, drop = ("ins", "del") if view == "accept" else ("del", "ins")
    parts = []
    for node in paragraph.iter(f"{{{W}}}t", f"{{{W}}}delText"):
        revision = next(
            (ancestor for ancestor in node.iterancestors() if ancestor.tag in
             (f"{{{W}}}ins", f"{{{W}}}del")),
            None,
        )
        if revision is not None and revision.tag == f"{{{W}}}{drop}":
            continue
        if revision is None or revision.tag == f"{{{W}}}{keep}":
            parts.append(node.text or "")
    return " ".join("".join(parts).split())


def test_package_has_required_parts_and_every_xml_part_is_well_formed(package) -> None:
    assert REQUIRED_PARTS <= set(package)
    for name, data in package.items():
        if name.endswith((".xml", ".rels")):
            etree.fromstring(data)  # raises if the part is not well-formed


def test_content_types_cover_every_part(package) -> None:
    types = etree.fromstring(package["[Content_Types].xml"])
    defaults = {node.get("Extension").lower() for node in types.findall(f"{{{CT}}}Default")}
    overrides = {node.get("PartName") for node in types.findall(f"{{{CT}}}Override")}

    for name in package:
        if name == "[Content_Types].xml":
            continue
        extension = name.rsplit(".", 1)[-1].lower()
        assert f"/{name}" in overrides or extension in defaults, name
    assert all(part.lstrip("/") in package for part in overrides)
    main = types.find(f"{{{CT}}}Override[@PartName='/word/document.xml']")
    assert main.get("ContentType").endswith("wordprocessingml.document.main+xml")


def test_relationships_point_at_parts_that_exist(package) -> None:
    for name in [name for name in package if name.endswith(".rels")]:
        source_dir = PurePosixPath(name).parent.parent
        relationships = etree.fromstring(package[name]).findall(f"{{{REL}}}Relationship")
        ids = [relationship.get("Id") for relationship in relationships]
        assert len(ids) == len(set(ids)), name
        for relationship in relationships:
            if relationship.get("TargetMode") == "External":
                continue
            target = relationship.get("Target")
            path = target.lstrip("/") if target.startswith("/") else str(source_dir / target)
            parts = []
            for piece in path.split("/"):
                if piece == "..":
                    parts.pop()
                elif piece not in ("", "."):
                    parts.append(piece)
            assert "/".join(parts) in package, f"{name} -> {target}"


def test_changes_are_revisions_with_author_date_and_unique_ids(body) -> None:
    revisions = body.findall(".//w:ins", NS) + body.findall(".//w:del", NS)
    assert revisions

    ids = [revision.get(f"{{{W}}}id") for revision in revisions]
    assert len(ids) == len(set(ids)) and all(value.isdigit() for value in ids)
    for revision in revisions:
        assert revision.get(f"{{{W}}}author") == "ScholarFix"
        assert ISO_DATE_RE.match(revision.get(f"{{{W}}}date"))
        assert revision.findall("w:r", NS)
        assert not revision.findall(".//w:ins", NS) and not revision.findall(".//w:del", NS)
    for deletion in body.findall(".//w:del", NS):
        assert deletion.findall(".//w:delText", NS) and not deletion.findall(".//w:t", NS)
    for insertion in body.findall(".//w:ins", NS):
        assert insertion.findall(".//w:t", NS) and not insertion.findall(".//w:delText", NS)


def test_accepting_or_rejecting_every_change_gives_rewrite_or_original(body) -> None:
    content = paragraphs(body)[2:]
    assert len(content) == len(ITEMS)

    for paragraph, item, accepted in zip(content, ITEMS, ACCEPTED, strict=True):
        original = " ".join(item.original.replace("\x0b", " ").split())
        rewrite = " ".join(item.rewrite.replace("\x0b", " ").split())
        assert text_of(paragraph, "reject") == original
        assert text_of(paragraph, "accept") == (rewrite if accepted else original)


def test_untouched_paragraphs_have_no_revisions(body) -> None:
    content = paragraphs(body)[2:]
    for paragraph, item, accepted in zip(content, ITEMS, ACCEPTED, strict=True):
        has_revisions = bool(paragraph.findall(".//w:ins", NS) + paragraph.findall(".//w:del", NS))
        assert has_revisions == (accepted and item.changed)
        if not has_revisions:
            runs = paragraph.findall("w:r/w:t", NS)
            assert len(runs) == 1
            assert runs[0].text == " ".join(item.original.replace("\x0b", " ").split())


def test_special_characters_survive(package, body) -> None:
    xml = package["word/document.xml"].decode("utf-8")
    special = paragraphs(body)[2 + 3]

    assert text_of(special, "accept") == SPECIAL_REWRITE
    assert text_of(special, "reject") == SPECIAL
    for character in "αΔ≤→ψ∑ᵢ²±σµ°Łő’ïÅ中文":
        assert character in xml, character
    assert "Paper: Introduction ∂" in xml
    assert "\x0b" not in xml


def test_xml_illegal_characters_are_removed() -> None:
    items = [RewriteItem("Bad \ud800 surrogate\x00 and \ufffe text.", "Bad surrogate and text.")]
    data = generate_tracked_changes_docx("Title\x01", items, [True])

    with zipfile.ZipFile(BytesIO(data)) as archive:
        document = etree.fromstring(archive.read("word/document.xml"))
    paragraph = document.find("w:body", NS).findall("w:p", NS)[2]
    assert text_of(paragraph, "reject") == "Bad surrogate and text."
    assert text_of(paragraph, "accept") == "Bad surrogate and text."


def test_page_is_a4(body) -> None:
    size = body.find("w:sectPr/w:pgSz", NS)
    # Twentieths of a point: 210 mm by 297 mm.
    assert abs(int(size.get(f"{{{W}}}w")) - 11906) <= 2
    assert abs(int(size.get(f"{{{W}}}h")) - 16838) <= 2


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is not installed")
def test_libreoffice_round_trip(tmp_path) -> None:
    source = tmp_path / "tracked.docx"
    source.write_bytes(generate_tracked_changes_docx("Round trip", ITEMS, ACCEPTED))
    subprocess.run(
        ["soffice", "--headless", "--convert-to", "odt", "--outdir", str(tmp_path), str(source)],
        check=True,
        timeout=120,
        capture_output=True,
    )
    with zipfile.ZipFile(tmp_path / "tracked.odt") as archive:
        content = archive.read("content.xml").decode("utf-8")
    assert "tracked-changes" in content and "changed-region" in content


# ---------------------------------------------------------------------------
# Clean rewrite PDF
# ---------------------------------------------------------------------------


def test_clean_rewrite_pdf_keeps_special_characters() -> None:
    fitz = pytest.importorskip("fitz")
    from reports.pdf_generator import generate_clean_rewrite_pdf, unicode_serif_fonts

    if unicode_serif_fonts()[0] == "Times-Roman":
        pytest.skip("No Unicode serif font is installed on this machine")
    text = "Greek α β Δ ψ, maths ≤ ∑ ∫ √ ± ∂ ∞ ≈, names Łukasiewicz Erdős Ţiţeica <b> & more."

    data = generate_clean_rewrite_pdf(text, title="Paper: Δ results")
    extracted = "".join(page.get_text() for page in fitz.open(stream=data, filetype="pdf"))

    assert "Paper: Δ results" in extracted
    for word in text.split():
        assert word in extracted, word
