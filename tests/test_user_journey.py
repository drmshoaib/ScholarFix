"""The first-time visitor's journey, driven through Streamlit's AppTest.

Each test starts a fresh session with a throwaway account database. Nothing here calls OpenAI,
Crossref or Stripe.
"""

from __future__ import annotations

import os
import re
import tempfile

import pytest

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

from streamlit.testing.v1 import AppTest  # noqa: E402

# An absolute path: newer Streamlit resolves a relative one against this file.
APP_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

import app as app_module  # noqa: E402
from feedback.findings import Finding  # noqa: E402
from feedback.reference_checker import ERROR as REFERENCE_ERROR  # noqa: E402
from feedback.reference_checker import ReferenceResult  # noqa: E402

TIMEOUT = 60


@pytest.fixture(autouse=True)
def signed_out(monkeypatch):
    """Run as a visitor with no account, whatever the developer's environment says."""
    # AppTest runs app.py afresh, so it reads the flag from config; the helpers read app's copy.
    monkeypatch.setattr("config.DEV_MODE", False)
    monkeypatch.setattr(app_module, "DEV_MODE", False)


def start(page: str | None = None) -> AppTest:
    at = AppTest.from_file(APP_SCRIPT, default_timeout=TIMEOUT)
    if page:
        at.query_params["page"] = page
    return at.run()


def html(at: AppTest) -> str:
    return " ".join(element.proto.body for element in at.get("html"))


def page_text(at: AppTest) -> str:
    parts = [html(at)]
    for kind in ("markdown", "caption", "warning", "error", "info"):
        parts.extend(element.value for element in getattr(at, kind))
    return " ".join(parts)


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


def open_sample(at: AppTest, step_button: str | None = None) -> AppTest:
    button(at, "Try the sample paper").click().run()
    assert not at.exception
    if step_button:
        button(at, step_button).click().run()
        assert not at.exception
    return at


def download_labels(at: AppTest) -> list[str]:
    return [element.proto.label for element in at.get("download_button")]


# ---------------------------------------------------------------------------
# Landing, sample, report
# ---------------------------------------------------------------------------


def test_landing_page_explains_the_product_and_offers_the_sample() -> None:
    at = start()
    assert not at.exception
    text = html(at)
    assert "Find the problems" in text
    assert "Free, with no account." in text
    assert at.file_uploader[0].label == "Upload your manuscript"
    assert "Try the sample paper" in [b.label for b in at.button]
    # The example cards say the paper is synthetic and deliberately flawed.
    assert "synthetic" in text and "deliberate mistakes" in text


def test_example_cards_are_labelled_buttons() -> None:
    at = start()
    labels = [b.label for b in at.button if b.label.startswith("Open the example:")]
    assert len(labels) == len(app_module.TRY_CARDS)


def test_sample_report_marks_severity_in_words() -> None:
    at = open_sample(start())
    assert at.session_state["file_name"] == app_module.SAMPLE_NAME
    text = html(at)
    assert "synthetic sample paper" in text
    cards = re.findall(r'<div class="finding finding-(\w+)">.*?</div></div>', text, flags=re.S)
    assert cards, "the report shows no findings"
    # Every card names its severity in text, not only by its colour.
    for severity in set(cards):
        label = app_module.SEVERITY_LABELS[severity]
        assert f'<span class="pill pill-{severity}">{label}</span>' in text
    # Quoted text says where it came from.
    assert "Where: Introduction" in text


def test_report_lists_what_was_checked_including_what_was_not_run() -> None:
    at = open_sample(start())
    panel = next(e for e in at.expander if e.label == "What we checked")
    body = " ".join(m.value for m in panel.markdown)
    assert "**Citations and references** (Done)" in body
    assert "**References online** (Not run)" in body
    assert "**Journal requirements** (Not run)" in body
    assert "**Your BibTeX file** (Not run)" in body  # the sample is LaTeX


def test_report_with_no_findings_says_what_that_means() -> None:
    at = AppTest.from_string(
        """
import app
app.init_session_state()
text = ("The method was applied to every sample in the collection and the results were "
        "recorded in a table for later comparison by the whole team. ") * 4
app.load_document("clean.tex", text.encode())
app.render_report_step()
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    text = page_text(at)
    assert "No findings." in text
    panel = next(e for e in at.expander if e.label == "What we checked")
    assert "No citations or reference list were found" in " ".join(m.value for m in panel.markdown)


# ---------------------------------------------------------------------------
# Feedback on findings
# ---------------------------------------------------------------------------


def test_finding_key_is_stable_and_short() -> None:
    finding = Finding("high", "Citations", "Citations with no matching reference")
    same = Finding("high", "Citations", "Citations with no matching reference", detail="other")
    other = Finding("medium", "Citations", "Citations with no matching reference")
    assert app_module.finding_key(finding) == app_module.finding_key(same)
    assert app_module.finding_key(finding) != app_module.finding_key(other)
    assert re.fullmatch(r"[0-9a-f]{10}", app_module.finding_key(finding))


def test_feedback_buttons_store_the_choice_and_acknowledge_it() -> None:
    at = open_sample(start())
    useful = [b for b in at.button if (b.key or "").startswith("useful_")]
    wrong = [b for b in at.button if (b.key or "").startswith("wrong_")]
    findings = at.session_state["findings"]
    assert len(useful) == len(wrong) == len(findings)

    useful[0].click().run()
    useful_key = app_module.finding_key(findings[0])
    assert at.session_state["finding_feedback"] == {useful_key: True}
    assert "Thanks, noted as useful." in html(at)

    wrong_buttons = [b for b in at.button if (b.key or "").startswith("wrong_")]
    wrong_buttons[0].click().run()
    other_key = app_module.finding_key(findings[1])
    assert at.session_state["finding_feedback"] == {useful_key: True, other_key: False}
    assert "Thanks, noted as not right." in html(at)

    # The choice can be taken back.
    button(at, "Change").click().run()
    assert len(at.session_state["finding_feedback"]) == 1


def test_record_finding_feedback_writes_session_state() -> None:
    at = AppTest.from_string(
        """
import app
from feedback.findings import Finding
app.init_session_state()
f = Finding("low", "Clarity", "Something")
app.record_finding_feedback(f, True)
st_state = __import__("streamlit").session_state
assert st_state["finding_feedback"] == {app.finding_key(f): True}
app.record_finding_feedback(f, False)
assert st_state["finding_feedback"] == {app.finding_key(f): False}
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception


def test_new_document_clears_feedback() -> None:
    at = open_sample(start())
    next(b for b in at.button if (b.key or "").startswith("useful_")).click().run()
    assert at.session_state["finding_feedback"]
    open_sample_again = button(at, "New document")
    open_sample_again.click().run()
    button(at, "Try the sample paper").click().run()
    assert at.session_state["finding_feedback"] == {}


# ---------------------------------------------------------------------------
# Improve (signed out) and export
# ---------------------------------------------------------------------------


def test_signed_out_improve_step_shows_an_example_and_a_way_on() -> None:
    at = open_sample(start(), "2. Improve the writing")
    text = page_text(at)
    assert "An example of how a rewrite is shown" in text
    assert "<ins>" in html(at)
    assert "Sign in to ask for a rewrite." in text
    labels = [b.label for b in at.button]
    assert "Sign in to continue" in labels and "Go to the downloads" in labels

    button(at, "Go to the downloads").click().run()
    assert not at.exception
    assert "Download the report (PDF)" in download_labels(at)


def test_sample_export_offers_report_and_example_word_file_without_sign_in() -> None:
    at = open_sample(start(), "3. Download")
    labels = download_labels(at)
    assert "Download the report (PDF)" in labels
    assert "Or download it as Markdown" in labels
    assert "Download an example (Word)" in labels
    assert "no AI service was used" in page_text(at)
    assert "Check another manuscript" in [b.label for b in at.button]


def test_export_for_an_uploaded_file_has_no_example_download() -> None:
    at = start()
    text = (
        "We study the mixing of salt in a small estuary using a simple model. "
        "The model has two layers and three parameters that we estimate from data. "
        "The results agree with earlier work on similar systems, as shown below."
    )
    at.file_uploader[0].upload("paper.tex", text.encode()).run()
    assert not at.exception
    assert at.session_state["file_name"] == "paper.tex"
    button(at, "3. Download").click().run()
    assert "Download an example (Word)" not in download_labels(at)
    assert "Download the report (PDF)" in download_labels(at)


def test_check_another_manuscript_returns_to_the_landing_page() -> None:
    at = open_sample(start(), "3. Download")
    button(at, "Check another manuscript").click().run()
    assert not at.exception
    assert "Find the problems" in html(at)


# ---------------------------------------------------------------------------
# Information pages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("page", list(app_module.INFO_PAGES))
def test_information_pages_render(page: str) -> None:
    at = start(page)
    assert not at.exception
    assert "Check a manuscript" in html(at)


def test_pricing_page_states_the_commercial_terms() -> None:
    text = page_text(start("pricing"))
    assert "no subscription" in text
    assert "one-off word packs" in text
    assert "1,000 words" in text
    assert "need no account" in text


def test_questions_page_describes_when_text_leaves_the_app() -> None:
    at = start("faq")
    answers = " ".join(m.value for expander in at.expander for m in expander.markdown)
    assert "OpenAI" in answers and "Crossref" in answers
    assert "only your reference list" in answers or "only your reference" in answers
    assert "Nobody" not in answers


def test_how_it_works_page_lists_the_checks_the_code_runs() -> None:
    text = html(start("how"))
    for phrase in ("Citations and references", "Reference verification", "40 words", "300 words"):
        assert phrase in text


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


def upload(name: str, data: bytes) -> AppTest:
    at = start()
    at.file_uploader[0].upload(name, data).run()
    assert not at.exception
    return at


def test_empty_upload_says_what_happened_and_what_to_do() -> None:
    at = upload("empty.docx", b"")
    # An empty .docx is not a valid file at all.
    assert at.error
    assert "empty.docx" in at.error[0].value
    assert "damaged" in at.error[0].value
    assert not at.session_state["raw_text"]

    at = upload("blank.tex", b"   \n")
    assert at.warning
    assert "We found no text in blank.tex" in at.warning[0].value
    assert "Check that you chose the right file" in at.warning[0].value


def test_unreadable_pdf_is_explained() -> None:
    at = upload("broken.pdf", b"this is not a pdf")
    assert at.error
    message = at.error[0].value
    assert message.startswith("We could not open broken.pdf.")
    assert "Check that it opens on your computer" in message
    assert not at.session_state["raw_text"]


def test_scanned_pdf_is_explained() -> None:
    message = app_module.upload_problem("scanned", "scan.pdf")[1]
    assert "scanned pages" in message and "Word or LaTeX" in message and "OCR" in message


def test_very_short_text_is_not_checked() -> None:
    at = upload("note.tex", b"Just a short note about nothing in particular.")
    assert at.warning
    assert "only 8 words" in at.warning[0].value
    assert not at.session_state["raw_text"]


def test_too_large_and_too_long_files_are_explained() -> None:
    level, message = app_module.upload_problem("too_large", "huge.pdf")
    assert level == "error" and "25 MB" in message and "one chapter at a time" in message
    level, message = app_module.upload_problem("too_long", "thesis.tex", 400_000)
    assert "400,000 words" in message and "one chapter or section at a time" in message
    assert "holds about 400,000 words, which is more than we can check in one go." in message


def test_over_limit_message_without_a_word_count_reads_plainly() -> None:
    level, message = app_module.upload_problem("too_long", "long.tex", 0)
    assert level == "error"
    assert message.startswith("long.tex is longer than we can check in one go.")
    assert "more text" not in message


def test_oversize_data_is_refused_without_reading_it() -> None:
    at = AppTest.from_string(
        """
import app
app.init_session_state()
data = b"x" * (app.MAX_UPLOAD_BYTES + 1)
app.load_document("big.tex", data)
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    assert "larger than 25 MB" in at.error[0].value


def test_failed_upload_does_not_replace_the_current_report() -> None:
    at = AppTest.from_string(
        """
import app
app.init_session_state()
app.load_document("good.tex", b"valid words " * 30, "Good paper")
app.load_document("bad.pdf", b"junk")
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    assert at.session_state["file_name"] == "Good paper"


def test_repeated_failure_for_the_same_file_does_not_read_it_again(monkeypatch) -> None:
    calls = []

    def fake_extract(name, data):
        calls.append(name)
        raise ValueError("unreadable")

    monkeypatch.setattr(app_module, "extract_document_with_quality", fake_extract)
    at = AppTest.from_string(
        """
import app
app.init_session_state()
app.load_document("bad.pdf", b"junk")
app.load_document("bad.pdf", b"junk")
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    assert len(at.error) == 2  # the message is shown each time
    assert len(calls) <= 1


def test_service_messages_say_what_to_do() -> None:
    for kind in ("crossref", "rewrite", "accounts"):
        message = app_module.SERVICE_MESSAGES[kind]
        assert "Try again" in message or "try again" in message
    assert "Crossref" in app_module.SERVICE_MESSAGES["crossref"]
    assert "balance" in app_module.SERVICE_MESSAGES["rewrite"]


def test_crossref_outage_message_is_shown(monkeypatch) -> None:
    def all_fail(references, on_progress=None):
        return [ReferenceResult(reference, REFERENCE_ERROR, "timeout") for reference in references]

    monkeypatch.setattr(app_module, "verify_references", all_fail)
    at = AppTest.from_string(
        """
import app
from pathlib import Path
app.init_session_state()
app.load_document("sample.tex", Path("assets/sample_manuscript.tex").read_bytes(), "Sample paper")
app.render_reference_control()
""",
        default_timeout=TIMEOUT,
    ).run()
    assert not at.exception
    button(at, "Verify references").click().run()
    assert not at.exception
    assert at.error and at.error[0].value == app_module.SERVICE_MESSAGES["crossref"]
    assert not at.session_state["reference_results"]
