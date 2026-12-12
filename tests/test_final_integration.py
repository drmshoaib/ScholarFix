"""The app with the manuscript workstream wired in, and its limits on uploads and lookups.

Driven through Streamlit's AppTest. Nothing here calls Crossref, OpenAI or Stripe.
"""

from __future__ import annotations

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
