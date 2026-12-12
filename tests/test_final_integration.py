"""The app with the manuscript workstream wired in, and its limits on uploads and lookups.

Driven through Streamlit's AppTest. Nothing here calls Crossref, OpenAI or Stripe.
"""

from __future__ import annotations

import io
import os
import tempfile

import pytest

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

from streamlit.testing.v1 import AppTest  # noqa: E402

import app as app_module  # noqa: E402
from feedback.reference_checker import CONFIRMED, ReferenceResult  # noqa: E402

TIMEOUT = 60


@pytest.fixture(autouse=True)
def signed_out(monkeypatch):
    monkeypatch.setattr("config.DEV_MODE", False)
    monkeypatch.setattr(app_module, "DEV_MODE", False)


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


# ---------------------------------------------------------------------------
# Crossref: runs per session (SEC-5)
# ---------------------------------------------------------------------------


def test_reference_checks_are_limited_per_session(monkeypatch) -> None:
    runs = []

    def all_confirmed(references, on_progress=None):
        runs.append(len(references))
        return [ReferenceResult(reference, CONFIRMED, "found") for reference in references]

    monkeypatch.setattr(app_module, "verify_references", all_confirmed)
    monkeypatch.setattr(app_module, "REFERENCE_CHECKS_PER_HOUR", 2)
    at = AppTest.from_string(
        """
import app
from pathlib import Path
app.init_session_state()
if not app.st.session_state.file_name:
    app.load_document(
        "sample.tex", Path("assets/sample_manuscript.tex").read_bytes(), "Sample paper"
    )
app.render_reference_control()
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception

    button(at, "Verify references").click().run()
    button(at, "Verify again").click().run()
    assert len(runs) == 2 and not at.warning

    button(at, "Verify again").click().run()
    assert not at.exception
    assert len(runs) == 2  # the third run in the hour was not sent
    message = at.warning[0].value
    assert "2 times in the last hour" in message and "about 60 minutes" in message
    assert "The rest of the report is unaffected." in message


def test_reference_check_wait_counts_only_the_last_hour(monkeypatch) -> None:
    monkeypatch.setattr(app_module, "REFERENCE_CHECKS_PER_HOUR", 2)
    at = AppTest.from_string(
        """
import app
state = app.st.session_state
state.reference_runs = [0.0, 1_000.0]
state.wait_full = app.reference_check_wait(now=1_800.0)   # both runs in the last hour
state.wait_after = app.reference_check_wait(now=3_700.0)  # the first has expired
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    assert at.session_state["wait_full"] == 30
    assert at.session_state["wait_after"] == 0


# ---------------------------------------------------------------------------
# Upload limits: what the visitor is told (SEC-2)
# ---------------------------------------------------------------------------


def load_file(path) -> AppTest:
    """Run the app's loader on the file at ``path`` and return the finished script run."""
    at = AppTest.from_string(
        f"""
import app
from pathlib import Path
app.init_session_state()
path = Path({str(path)!r})
app.load_document(path.name, path.read_bytes())
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    return at


def test_a_pdf_with_too_many_pages_is_explained(tmp_path) -> None:
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    for _ in range(1_200):
        document.new_page(width=10, height=10)
    path = tmp_path / "thesis.pdf"
    path.write_bytes(document.tobytes(garbage=3, deflate=True))

    message = load_file(path).error[0].value

    assert "has 1,200 pages, and we read up to 1,000 at a time" in message
    assert "Upload one chapter or section at a time." in message


def test_a_word_file_that_unpacks_too_far_is_explained(tmp_path) -> None:
    pytest.importorskip("docx")
    from tests.test_security_uploads import docx_bytes, rebuild_docx, zero_bytes

    path = tmp_path / "bomb.docx"
    path.write_bytes(
        rebuild_docx(docx_bytes(), add={"word/media/zeros.bin": zero_bytes(120 << 20)})
    )

    message = load_file(path).error[0].value

    assert "unpacks to more than 100 MB" in message
    assert "Save a copy without them, or upload one chapter at a time." in message


def test_too_much_latex_is_explained(tmp_path) -> None:
    path = tmp_path / "huge.tex"
    path.write_bytes(b"The tides mix the estuary. " * 200_000)  # 5.4 MB

    message = load_file(path).error[0].value

    assert "holds more text, more than we can check in one go" in message
    assert "Upload one chapter or section at a time." in message


def test_an_oversized_bib_file_is_refused_with_a_message(monkeypatch) -> None:
    class Upload:
        name = "everything.bib"

        def getvalue(self) -> bytes:
            return b"@article{a, title={T}}\n" * 300_000  # 6.9 MB

    monkeypatch.setattr(app_module.st, "file_uploader", lambda *args, **kwargs: Upload())
    at = AppTest.from_string(
        """
import app
app.init_session_state()
app.render_bib_control()
""",
        default_timeout=TIMEOUT,
    ).run()

    assert not at.exception
    assert "is larger than 5 MB" in at.error[0].value
    assert at.session_state["bib_text"] == "" and at.session_state["bib_name"] is None


def test_a_latin1_bib_file_keeps_its_accents(monkeypatch) -> None:
    class Upload:
        name = "refs.bib"

        def getvalue(self) -> bytes:
            return "@article{muller, author={M\xfcller, A.}, title={Tides}}".encode("latin-1")

    monkeypatch.setattr(app_module.st, "file_uploader", lambda *args, **kwargs: Upload())
    at = AppTest.from_string(
        """
import app
app.init_session_state()
app.st.session_state.check_text = "Tides [1]."
app.render_bib_control()
""",
        default_timeout=TIMEOUT,
    ).run()

    assert "Müller" in at.session_state["bib_text"]


# ---------------------------------------------------------------------------
# Word text: [equation] markers and blank-line paragraphs through rewriting and export
# ---------------------------------------------------------------------------

WORD_TEXT = (
    "Introduction\n\n"
    "The mixing time in the estuary is set by the tidal range and by the river flow.\n\n"
    "[equation] (1)\n\n"
    "where [equation] is the mixing time and the flux through the mouth is very small.\n\n"
    "[equation]\n\n"
    "The salt then reaches far upstream in very dry summers with little river flow."
)


def test_display_equations_stay_in_place_and_are_not_rewritten() -> None:
    from feedback.rewrite import plan_passages

    passages = plan_passages(WORD_TEXT)

    assert passages == [
        ("The mixing time in the estuary is set by the tidal range and by the river flow.", True),
        ("[equation] (1)", False),
        ("where [equation] is the mixing time and the flux through the mouth is very small.", True),
        ("[equation]", False),
        ("The salt then reaches far upstream in very dry summers with little river flow.", True),
    ]


def test_the_marker_matches_the_word_parser() -> None:
    pytest.importorskip("docx")
    from feedback.rewrite import EQUATION_MARKER
    from parsers.docx_parser import EQUATION_PLACEHOLDER

    assert EQUATION_MARKER == EQUATION_PLACEHOLDER


@pytest.mark.parametrize(
    ("rewrite", "problem"),
    [
        ("where [equation] denotes the mixing time and the flux.", ""),
        ("where the mixing time is shown and the flux.", "maths"),
        ("where [equation] is the mixing time and [equation] the flux.", "maths"),
        ("where [Equation] is the mixing time and the flux.", "maths"),
    ],
)
def test_a_rewrite_must_keep_each_equation_marker(rewrite: str, problem: str) -> None:
    from feedback.rewrite import check_rewrite

    assert check_rewrite("where [equation] is the mixing time and the flux.", rewrite) == problem


def test_the_prompt_explains_equation_markers_only_when_there_are_some() -> None:
    from feedback.ai_suggestions import build_messages

    with_marker = build_messages("where [equation] is the mixing time.")[0]["content"]
    without = build_messages("The mixing time is short.")[0]["content"]

    assert "every [equation] marker" in with_marker
    assert "[equation]" not in without


def test_a_rewrite_that_drops_an_equation_is_not_used() -> None:
    from feedback.rewrite import plan_passages, rewrite_passages
    from tests.test_rewrite_recovery import ScriptedClient, completion

    def respond(passage, _number, _messages):
        return completion(passage.replace("very ", "").replace("[equation] ", ""))

    client = ScriptedClient(respond)
    passages = plan_passages(WORD_TEXT)
    items = rewrite_passages(passages, client=client, max_workers=1)

    assert [item.changed for item in items] == [False, False, False, False, True]
    assert items[2].failure == "maths" and items[2].rewrite == items[2].original
    assert not any(passage.startswith("[equation]") for passage, _ in client.calls)


def test_tracked_changes_keep_equation_markers_as_unchanged_text() -> None:
    pytest.importorskip("docx")
    from docx import Document

    from feedback.rewrite import RewriteItem, plan_passages
    from reports.docx_generator import generate_tracked_changes_docx

    items = [
        RewriteItem(passage, passage.replace("very ", "") if rewritable else passage)
        for passage, rewritable in plan_passages(WORD_TEXT)
    ]
    data = generate_tracked_changes_docx("Introduction", items, [True] * len(items))

    body = Document(io.BytesIO(data)).element.body  # python-docx knows the w: prefix
    changed = "".join(body.xpath(".//w:ins//w:t/text() | .//w:del//w:delText/text()"))
    # Each paragraph's text outside any revision.
    texts = ["".join(p.xpath("./w:r/w:t/text()")) for p in body.xpath(".//w:p")]

    assert "very" in changed and "[equation]" not in changed
    assert "[equation] (1)" in texts and "[equation]" in texts
    assert any(text.startswith("where [equation] is the mixing time") for text in texts)
    assert any("marks where your file has an equation" in text for text in texts)


def test_a_word_file_with_equations_goes_from_upload_to_export() -> None:
    pytest.importorskip("docx")
    from feedback.rewrite import RewriteItem, final_text, plan_passages
    from parsers import extract_document
    from reports.docx_generator import generate_tracked_changes_docx
    from tests.synthetic_docs import docx_with_features

    raw, _check = extract_document("features.docx", docx_with_features())
    passages = plan_passages(raw)
    items = [RewriteItem(text, text) for text, _ in passages]

    assert any(text.startswith("[equation]") and not rewritable for text, rewritable in passages)
    assert final_text(items, [True] * len(items)).count("[equation]") == raw.count("[equation]")
    assert generate_tracked_changes_docx("Paper", items, [True] * len(items))


# ---------------------------------------------------------------------------
# Extraction quality and confidence in the report
# ---------------------------------------------------------------------------

SPACED_LINES = [
    "A B S T R A C T",
    "M E T H O D S",
    "R E S U L T S",
    "The tidal range sets the rate of mixing along the estuary in every season [1].",
    "The river flow sets how far the salt reaches upstream in dry summers [2].",
    "We measured the salinity at twelve stations over two spring-neap cycles.",
    "Earlier surveys found the same pattern in other estuaries [3].",
    "References",
    "[1] Smith, A. Tides in estuaries. Journal of Mixing 3, 2020.",
    "[2] Jones, B. Salt and rivers. Coastal Letters 4, 2019.",
]


def letter_spaced_pdf() -> bytes:
    """A PDF whose headings come out letter by letter: read, but rated poor."""
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    page = document.new_page()
    for number, line in enumerate(SPACED_LINES):
        page.insert_text((72, 72 + 16 * number), line, fontsize=10)
    return document.tobytes()


def report_html(at: AppTest) -> str:
    return " ".join(element.proto.body for element in at.get("html"))


def test_a_poorly_read_pdf_shows_the_notice_and_each_findings_confidence() -> None:
    from feedback.findings import CONFIDENCE_LABELS
    from tests.test_user_journey import upload

    at = upload("spaced.pdf", letter_spaced_pdf())

    notices = [warning.value for warning in at.warning]
    notice = next(text for text in notices if "could not be read reliably" in text)
    assert "came out letter by letter" in notice
    assert "upload that instead: we read those more reliably than a PDF" in notice

    findings = at.session_state["findings"]
    lowered = [finding for finding in findings if finding.confidence != "high"]
    assert lowered  # a poor reading lowers the confidence of the other findings
    page = report_html(at)
    assert page.count('class="finding-confidence"') == len(lowered)
    assert CONFIDENCE_LABELS["low"] in page


def test_a_latin1_latex_file_shows_the_fair_notice_without_suggesting_a_pdf_swap() -> None:
    from tests.test_user_journey import upload

    data = (
        "Caf\xe9 owners measured the tidal flux at twelve stations in every season [1]. "
        "The river flow sets how far the salt reaches upstream in dry summers [2].\n\n"
        "References\n\n[1] Smith, A. Tides. 2020.\n\n[2] Jones, B. Salt. 2019.\n"
    ).encode("latin-1")

    at = upload("cafe.tex", data)

    notice = next(w.value for w in at.warning if "may not have been read correctly" in w.value)
    assert "not valid UTF-8" in notice
    assert "Check the text below before acting on the findings." in notice
    assert "upload that instead" not in notice


def test_a_cleanly_read_file_has_no_notice_and_labels_only_uncertain_findings() -> None:
    from tests.test_user_journey import open_sample, start

    at = open_sample(start())

    assert not [w for w in at.warning if "read" in w.value and "file" in w.value]
    findings = at.session_state["findings"]
    uncertain = [finding for finding in findings if finding.confidence != "high"]
    assert report_html(at).count('class="finding-confidence"') == len(uncertain)


def test_the_findings_receive_the_rating_and_the_integrity_inputs(monkeypatch) -> None:
    received = {}
    original = app_module.build_findings

    def recording(*args, **kwargs):
        received.update(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(app_module, "build_findings", recording)
    at = AppTest.from_string(
        """
import app
from pathlib import Path
app.init_session_state()
app.load_document("sample.tex", Path("assets/sample_manuscript.tex").read_bytes())
state = app.st.session_state
state.quality_after_load = state.extraction_quality
state.kind_after_load = state.source_kind
app.reset_document()
""",
        default_timeout=TIMEOUT,
    ).run()

    assert not at.exception
    assert received["quality"].level in ("good", "fair", "poor")
    assert received["check_text"] and received["source_kind"] == "tex"
    assert received["bib_text"] == ""
    assert at.session_state["quality_after_load"]["source"] == "tex"
    assert at.session_state["kind_after_load"] == "tex"
    assert at.session_state["extraction_quality"] is None
    assert at.session_state["source_kind"] == ""


def test_extraction_notice_wording() -> None:
    assert app_module.extraction_notice(None) == ""
    assert app_module.extraction_notice({"level": "good", "source": "pdf"}) == ""
    notice = app_module.extraction_notice(
        {"level": "fair", "reasons": ["Some characters could not be decoded."], "source": "pdf"}
    )
    assert notice.startswith("Parts of the text may not have been read correctly")
    assert "Some characters could not be decoded." in notice
    assert "Word or LaTeX file" in notice
