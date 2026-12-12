"""Escaping of manuscript-derived text in the page, the reports and the exports.

Every ``st.html`` call that shows text from an upload must escape it. Text shown through
``st.write``, ``st.error`` and similar is Markdown: raw HTML is not rendered there, but
links and remote images are (SEC-12).
"""

from __future__ import annotations

import io
import os
import tempfile

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import pytest  # noqa: E402

import app  # noqa: E402
import config  # noqa: E402
from feedback.citation_checker import analyse_citations  # noqa: E402
from feedback.findings import Finding, Quote  # noqa: E402
from feedback.rewrite import RewriteItem  # noqa: E402
from utils.diff_utils import diff_highlight  # noqa: E402

testing = pytest.importorskip("streamlit.testing.v1")

XSS = '<img src=x onerror="alert(1)"><script>alert(2)</script>"\'&'
RAW_MARKERS = ("<img src=x", "<script>")
ESCAPED_MARKER = "&lt;img src=x"


def hostile_finding() -> Finding:
    return Finding(
        severity="high",
        category=XSS,
        title=XSS,
        detail=XSS,
        quotes=(Quote(XSS, XSS), Quote(XSS)),
        suggestion=XSS,
    )


def assert_escaped(html: str) -> None:
    for marker in RAW_MARKERS:
        assert marker not in html
    assert ESCAPED_MARKER in html


@pytest.fixture
def captured_html(monkeypatch) -> list[str]:
    calls: list[str] = []
    monkeypatch.setattr(app.st, "html", lambda body, *args, **kwargs: calls.append(body))
    return calls


# ---------------------------------------------------------------------------
# Helpers called directly
# ---------------------------------------------------------------------------


def test_render_finding_escapes_every_field(captured_html: list[str]) -> None:
    app.render_finding(hostile_finding())

    html = "".join(captured_html)
    assert_escaped(html)
    assert html.count(ESCAPED_MARKER) >= 7  # title, category, detail, 2 quotes, location, action


def test_text_panel_escapes_its_label(captured_html: list[str]) -> None:
    from html import escape

    app.text_panel(XSS, escape(XSS))

    assert_escaped("".join(captured_html))


def test_try_preview_escapes_findings() -> None:
    findings = [
        Finding("high", "Citations", XSS, detail=XSS),
        Finding("medium", "Clarity", XSS, quotes=(Quote(XSS + " the the " + XSS),)),
    ]
    for key in ("citations", "sentences"):
        assert_escaped(app.try_preview(key, findings))


@pytest.mark.parametrize(
    ("original", "rewrite"),
    [
        (XSS, "plain text"),
        ("plain text", XSS),
        ("</del><script>alert(1)</script>", "</ins><img src=x onerror=alert(1)>"),
        ('a "quoted" <b>bold</b> & more', 'a "quoted" <i>it</i> & more'),
    ],
)
def test_diff_highlight_escapes_hostile_text(original: str, rewrite: str) -> None:
    html = diff_highlight(original, rewrite)

    for allowed in ("<del>", "</del>", "<ins>", "</ins>"):
        html = html.replace(allowed, "")
    assert "<" not in html and ">" not in html


# ---------------------------------------------------------------------------
# The running app
# ---------------------------------------------------------------------------


@pytest.fixture
def app_test(tmp_path, monkeypatch):
    """An AppTest for app.py with a throwaway ledger and development sign-in."""
    import streamlit as st

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DEV_MODE", True)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    st.cache_resource.clear()
    st.cache_data.clear()

    def build(**state):
        at = testing.AppTest.from_file(str(app.__file__), default_timeout=30)
        for key, value in state.items():
            at.session_state[key] = value
        return at

    yield build
    st.cache_resource.clear()


def html_bodies(at) -> str:
    return "\n".join(element.proto.body for element in at.get("html"))


def hostile_document(**extra) -> dict:
    state = {
        "file_name": XSS + ".tex",
        "raw_text": "Some text about results. " + XSS,
        "check_text": "Some text about results \\cite{a}.",
        "is_latex": True,
        "bib_name": XSS + ".bib",
        "findings": [hostile_finding()],
        "citation_summary": [],
    }
    state.update(extra)
    return state


def test_report_step_escapes_manuscript_text(app_test) -> None:
    at = app_test(**hostile_document()).run()

    assert not at.exception
    assert_escaped(html_bodies(at))


def test_rewrite_review_escapes_original_and_rewrite(app_test) -> None:
    items = [RewriteItem(original=XSS + " first words here", rewrite="first " + XSS)]
    at = app_test(
        **hostile_document(
            step_choice="Improve",
            rewrite_items=items,
            rewrite_accepted=[True],
            rewrite_section=XSS,
        )
    ).run()

    assert not at.exception
    assert_escaped(html_bodies(at))


def test_export_step_escapes_section_and_file_names(app_test) -> None:
    items = [RewriteItem(original="first words here", rewrite="first new words here")]
    at = app_test(
        **hostile_document(
            step_choice="Export",
            rewrite_items=items,
            rewrite_accepted=[True],
            rewrite_section=XSS,
        )
    ).run()

    assert not at.exception
    assert_escaped(html_bodies(at))


def test_summary_lines_from_the_bib_file_are_not_rendered_as_markdown(app_test) -> None:
    """SEC-12: .bib keys in the "What we checked" panel are shown as text."""
    bib = (
        "@article{![x](https://tracker.invalid/p.png),\n title={T}, author={A}, year={2020},"
        " journal={J}}\n@article{a, title={T}, author={B}, year={2020}, journal={J}}"
    )
    summary = analyse_citations("Some text \\cite{a}.", bib).summary
    assert any("](https://tracker.invalid" in line for line in summary)
    at = app_test(**hostile_document(bib_text=bib, citation_summary=summary)).run()

    rendered_markdown = [element.value for element in at.markdown]
    assert not any("![x](https://tracker.invalid" in value for value in rendered_markdown)


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("![x](https://tracker.invalid/p.png)", r"\!\[x\]\(https\://tracker.invalid/p.png\)"),
        ("[click](javascript:alert(1))", r"\[click\]\(javascript\:alert\(1\)\)"),
        ("<https://tracker.invalid>", r"\<https\://tracker.invalid\>"),
        (":red[big] $x^2$ **b** `c` ~s~ # h | t", None),
        ("first line\n# heading", r"first line \# heading"),
        ("chapter-2.final.pdf", "chapter-2.final.pdf"),
        ("a_b@example.com", r"a\_b@example.com"),
    ],
)
def test_markdown_text_is_escaped(value: str, shown: str | None) -> None:
    escaped = app.md_text(value)

    if shown is not None:
        assert escaped == shown
    for special in "[]()<>*`~$:#|_!":
        assert special not in escaped.replace("\\" + special, "")


def test_a_hostile_file_name_is_not_rendered_as_markdown() -> None:
    """SEC-12: the name of a file that cannot be read appears in the message as text."""
    name = "![x](https://tracker.invalid/p.png).pdf"
    level, message = app.upload_problem("unreadable", name)

    assert level == "error"
    assert "![x](https://tracker.invalid" not in message
    assert "tracker.invalid/p.png" in message


def test_unknown_page_parameter_does_not_reach_the_file_system(app_test) -> None:
    at = app_test()
    at.query_params["page"] = "../../../../etc/passwd"
    at.run()

    assert not at.exception
    page_text = html_bodies(at) + "".join(element.value for element in at.markdown)
    assert "root:" not in page_text
    assert "Find the problems" in page_text  # the landing page


def test_legal_pages_render_no_raw_html() -> None:
    for page in app.LEGAL_PAGES:
        text = app.legal_page_text(page)
        assert "<" not in text and ">" not in text


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

LINK_MARKUP = '<link href="https://evil.example">click</link><a href="javascript:alert(1)">a</a>'
IMAGE_MARKUP = '<img src="/etc/hosts" width="10" height="10"/>'


def test_report_pdf_treats_markup_as_text() -> None:
    """ReportLab would turn these tags into a link annotation or read a local image."""
    pytest.importorskip("reportlab")
    from reports.pdf_generator import generate_report_pdf

    finding = Finding(
        "high",
        LINK_MARKUP,
        LINK_MARKUP + IMAGE_MARKUP,
        detail=IMAGE_MARKUP,
        quotes=(Quote(LINK_MARKUP, IMAGE_MARKUP),),
        suggestion=LINK_MARKUP,
    )
    pdf = generate_report_pdf(LINK_MARKUP + ".pdf", [finding], [LINK_MARKUP], LINK_MARKUP)

    assert pdf.startswith(b"%PDF")
    assert b"/URI" not in pdf


def test_clean_rewrite_pdf_treats_markup_as_text() -> None:
    pytest.importorskip("reportlab")
    from reports.pdf_generator import generate_clean_rewrite_pdf

    pdf = generate_clean_rewrite_pdf(LINK_MARKUP + IMAGE_MARKUP, title=LINK_MARKUP)

    assert pdf.startswith(b"%PDF")
    assert b"/URI" not in pdf


def test_tracked_changes_docx_keeps_markup_as_text() -> None:
    pytest.importorskip("docx")
    from docx import Document

    from reports.docx_generator import generate_tracked_changes_docx

    original = 'Results <w:t>injected</w:t> & "quoted" text here'
    rewrite = 'Results <w:p/> & "quoted" new text here'
    data = generate_tracked_changes_docx(XSS, [RewriteItem(original, rewrite)], [True])

    document = Document(io.BytesIO(data))
    body = document.element.body.xml
    assert "&lt;w:t&gt;injected&lt;/w:t&gt;" in body
    assert "<w:t>injected</w:t>" not in body
