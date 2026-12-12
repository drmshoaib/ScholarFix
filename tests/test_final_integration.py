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
