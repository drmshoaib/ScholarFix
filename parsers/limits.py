"""Limits on what an upload may unpack to (SEC-2).

Streamlit refuses uploads over 25 MB, but a small file can unpack to far more: a Word file is
a zip archive, a PDF page stream is compressed, and LaTeX macros expand. Each parser checks
its limit before or while it reads, never after, and raises ``DocumentTooLarge`` so that the
app can tell the visitor the file is too large and what to do.

The limits come from ``config`` and are generous for a long thesis: 1,000 PDF pages,
2,000,000 characters of text (about 300,000 words, three times a long thesis), 100 MB
unpacked for a Word file, 10 MB of drawing instructions for one PDF page, 5 MB of LaTeX
source, and 5,000,000 characters after LaTeX macros.
"""

from __future__ import annotations

import io
import zipfile
import zlib

import config

# A zip member larger than this, that unpacks to more than ``_MAX_RATIO`` times its packed size,
# is refused. Images are stored packed already; zeros pack about 1,000 to 1. Word's XML packs
# about 10 to 1, but a long run of similar paragraphs packs past 100 to 1, so the check starts
# at 10 MB, where a body of text would already be over the character limit.
_RATIO_CHECK_BYTES = 10 << 20
_MAX_RATIO = 100
_MAX_DOCX_MEMBERS = 1_000
_CHUNK = 1 << 20


class DocumentTooLarge(ValueError):
    """An upload is over one of the limits. ``kind`` names the limit:

    ``"pages"`` (PDF pages), ``"page"`` (one PDF page's drawing instructions, in bytes),
    ``"text"`` (characters of text, or bytes of LaTeX source) or ``"archive"`` (bytes a Word
    file unpacks to). ``limit`` and ``actual`` are in the limit's own unit; ``actual`` is
    ``None`` when reading stopped before the end.
    """

    def __init__(self, kind: str, limit: int, actual: int | None = None) -> None:
        super().__init__(f"{kind} over the limit of {limit:,}")
        self.kind = kind
        self.limit = limit
        self.actual = actual


def check_text_length(characters: int) -> None:
    """Refuse text longer than ``MAX_EXTRACTED_CHARS``."""
    if characters > config.MAX_EXTRACTED_CHARS:
        raise DocumentTooLarge("text", config.MAX_EXTRACTED_CHARS, characters)


def check_latex_source(data: bytes) -> None:
    """Refuse LaTeX source over ``MAX_LATEX_BYTES`` before it is decoded."""
    if len(data) > config.MAX_LATEX_BYTES:
        raise DocumentTooLarge("text", config.MAX_LATEX_BYTES, len(data))


def check_docx_archive(data: bytes) -> None:
    """Refuse a Word file whose parts unpack to more than ``MAX_DOCX_UNPACKED_BYTES``.

    The sizes the archive declares are checked first, without unpacking anything: the number
    of parts, their total, and the ratio of each large part to its packed size. Then each part
    is unpacked in 1 MB pieces, counted and thrown away, so the actual total is checked too
    without ever holding more than one piece. ``zipfile`` stops a part at its declared size
    and checks its CRC, so a part that hides more data than it declares is refused as damaged.
    A file that is not a zip archive is left for the Word reader to report.
    """
    limit = config.MAX_DOCX_UNPACKED_BYTES
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return
    with archive:
        members = archive.infolist()
        if len(members) > _MAX_DOCX_MEMBERS:
            raise DocumentTooLarge("archive", limit)
        declared = sum(member.file_size for member in members)
        if declared > limit:
            raise DocumentTooLarge("archive", limit, declared)
        for member in members:
            packed = max(member.compress_size, 1)
            if member.file_size > _RATIO_CHECK_BYTES and member.file_size > _MAX_RATIO * packed:
                raise DocumentTooLarge("archive", limit, declared)

        unpacked = 0
        for member in members:
            with archive.open(member) as part:
                while chunk := part.read(_CHUNK):
                    unpacked += len(chunk)
                    if unpacked > limit:
                        raise DocumentTooLarge("archive", limit)


def inflated_length(raw: bytes, limit: int) -> int:
    """Length of FlateDecode data once unpacked, counted in 1 MB pieces.

    Counting stops once it passes ``limit``, so a stream that unpacks to gigabytes costs no
    more than ``limit`` bytes of work and one piece of memory. Damaged data counts as far as
    it could be unpacked.
    """
    inflater = zlib.decompressobj()
    total = 0
    pending = raw
    try:
        while pending and total <= limit:
            piece = inflater.decompress(pending, _CHUNK)
            if not piece and inflater.unconsumed_tail == pending:
                break
            total += len(piece)
            pending = inflater.unconsumed_tail
    except zlib.error:
        pass
    return total


def check_pdf_page_content(document, page) -> None:
    """Refuse a PDF page whose drawing instructions unpack to more than ``MAX_PDF_PAGE_BYTES``.

    A page's content stream is compressed, so a few kilobytes can hold millions of characters
    that PyMuPDF would otherwise lay out in memory before the text could be counted. Streams
    packed with FlateDecode alone, which is nearly all of them, are unpacked here in pieces
    and counted; any other is counted as stored, and is left to the character limit that
    ``extract_pdf`` applies after each page.
    """
    limit = config.MAX_PDF_PAGE_BYTES
    total = 0
    for xref in page.get_contents():
        _kind, value = document.xref_get_key(xref, "Filter")
        if value in ("/FlateDecode", "[/FlateDecode]"):
            total += inflated_length(document.xref_stream_raw(xref) or b"", limit - total)
        else:
            total += len(document.xref_stream_raw(xref) or b"")
        if total > limit:
            raise DocumentTooLarge("page", limit)
