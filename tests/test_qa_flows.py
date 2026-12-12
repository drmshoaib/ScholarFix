"""QA: the main flows through the running app, and how it behaves when a service fails.

Streamlit's AppTest runs app.py in-process. Sign-in is the development account. Stripe is
off, or replaced by a fake ``stripe`` module for the return from a payment; OpenAI and
Crossref are never called.
"""

from __future__ import annotations

import os
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import pytest  # noqa: E402

import app  # noqa: E402
import config  # noqa: E402
from accounts.store import AccountStore  # noqa: E402
from feedback.reference_checker import Reference, ReferenceResult  # noqa: E402

testing = pytest.importorskip("streamlit.testing.v1")


@pytest.fixture
def app_test(tmp_path: Path, monkeypatch):
    import streamlit as st

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DEV_MODE", True)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    st.cache_resource.clear()
    st.cache_data.clear()

    def build():
        return testing.AppTest.from_file(str(app.__file__), default_timeout=60)

    yield build
    st.cache_resource.clear()


def click(at, label: str):
    matches = [button for button in at.button if button.label == label]
    assert matches, f"no button labelled {label!r}"
    return matches[0].click().run()


def html_bodies(at) -> str:
    return "\n".join(element.proto.body for element in at.get("html"))


def test_sample_paper_report_improve_and_export(app_test) -> None:
    at = app_test().run()
    assert not at.exception

    at = click(at, "Try the sample paper")
    assert not at.exception
    assert at.session_state.file_name == app.SAMPLE_NAME
    assert "to fix before you submit" in html_bodies(at)

    at = click(at, "2. Improve the writing")
    assert not at.exception
    assert "Suggest a rewrite" in [button.label for button in at.button]

    at = click(at, "3. Download")
    assert not at.exception
    assert "No rewrite yet" in html_bodies(at)


def test_new_document_returns_to_the_landing_page(app_test) -> None:
    at = click(app_test().run(), "Try the sample paper")

    at = click(at, "New document")

    assert not at.exception
    assert not at.session_state.raw_text
    assert "Find the problems" in html_bodies(at)


RETURNED = "cs_test_" + "r" * 24  # the Checkout Session the browser returns from


def fake_stripe(monkeypatch, payment_status: str, status: str) -> list[str]:
    """Put a fake ``stripe`` module in place, with one Checkout Session; returns the ids read.

    The app's own StripeGateway imports it, so the return goes through the real gateway,
    settlement and ledger code. Nothing reaches Stripe.
    """
    retrieved: list[str] = []
    session = {
        "id": RETURNED,
        "object": "checkout.session",
        "payment_status": payment_status,
        "status": status,
        "client_reference_id": app.DEV_EMAIL,
        "metadata": {"plan_id": "pack_small"},
        "amount_total": 900,
        "currency": "gbp",
        "payment_intent": "pi_returned",
    }

    def retrieve(session_id, **_kwargs):
        retrieved.append(session_id)
        if session_id != RETURNED:
            raise RuntimeError("No such checkout.session")
        return session

    def refuse(*_args, **_kwargs):
        raise RuntimeError("not used in this test")

    module = types.ModuleType("stripe")
    module.checkout = types.SimpleNamespace(
        Session=types.SimpleNamespace(retrieve=retrieve, create=refuse, list=refuse)
    )
    module.Price = types.SimpleNamespace(retrieve=refuse)
    monkeypatch.setitem(sys.modules, "stripe", module)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_" + "k" * 24)
    return retrieved


def returning(app_test, outcome: str):
    at = app_test()
    at.query_params["checkout"] = outcome
    at.query_params["session_id"] = RETURNED
    return at.run()


def test_returning_from_a_paid_checkout_credits_the_words_once(
    app_test, tmp_path: Path, monkeypatch
) -> None:
    """ACC-9: ?checkout=success goes through sync_account, the gateway and the ledger."""
    store = AccountStore(tmp_path / "ledger.db")
    store.record_checkout_started(RETURNED, app.DEV_EMAIL, "pack_small", 10_000)
    retrieved = fake_stripe(monkeypatch, "paid", "complete")

    at = returning(app_test, "success")

    assert not at.exception
    assert retrieved == [RETURNED]
    assert store.balance(app.DEV_EMAIL) == config.FREE_TRIAL_WORDS + 10_000
    assert store.purchase(RETURNED).status == "credited"
    assert store.pending_checkouts(app.DEV_EMAIL) == []

    replay = returning(app_test, "success")  # the same return link opened again

    assert not replay.exception
    assert retrieved == [RETURNED]  # settled, so not read again
    assert store.balance(app.DEV_EMAIL) == config.FREE_TRIAL_WORDS + 10_000


def test_cancelled_payment_is_reported_and_credits_nothing(
    app_test, tmp_path: Path, monkeypatch
) -> None:
    """With payments on, the unfinished checkout is read from Stripe and left pending."""
    store = AccountStore(tmp_path / "ledger.db")
    store.record_checkout_started(RETURNED, app.DEV_EMAIL, "pack_small", 10_000)
    retrieved = fake_stripe(monkeypatch, "unpaid", "open")

    at = returning(app_test, "cancelled")

    assert not at.exception
    assert any("cancelled" in element.value for element in at.info)
    assert retrieved == [RETURNED]
    assert store.balance(app.DEV_EMAIL) == config.FREE_TRIAL_WORDS
    assert store.pending_checkouts(app.DEV_EMAIL) == [RETURNED]


def test_rewrite_with_openai_unavailable_charges_nothing(tmp_path: Path, monkeypatch) -> None:
    """No API key: the rewrite fails with a message and the balance is untouched."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = AccountStore(tmp_path / "ledger.db")
    store.add_words("author@example.com", 1_000, "Purchase")
    app.init_session_state()
    monkeypatch.setitem(app.st.session_state, "is_latex", False)
    monkeypatch.setitem(app.st.session_state, "rewrite_items", [])
    monkeypatch.setattr(app, "account_store", lambda: store)
    monkeypatch.setattr(app, "current_email", lambda: "author@example.com")
    section = "\n\n".join([" ".join(["word"] * 50) + "."] * 3)

    app.run_rewrite("Results", section, "Neutral", "Specialists in my field", "Light")

    assert store.balance("author@example.com") == 1_000
    assert app.st.session_state.rewrite_items == []


def test_free_checks_still_work_when_the_database_is_down(app_test, monkeypatch) -> None:
    """QA-2: a database outage costs sign-in and rewrites, not the free report.

    Without psycopg installed this goes through the store's import error; with it, through
    ``DatabaseUnavailable`` (also covered in test_handover_and_app_platform.py).
    """
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://user:pw@unreachable.invalid/db")

    at = app_test().run()

    assert not at.exception
    assert "Find the problems" in html_bodies(at)


def test_return_from_stripe_does_not_claim_a_payment_that_was_not_verified(app_test) -> None:
    """ACC-10: with nothing credited, the message must not say the payment was received."""
    at = app_test()
    at.query_params["checkout"] = "success"
    at.query_params["session_id"] = "cs_test_" + "a" * 24
    at.run()

    assert not at.exception
    messages = [element.value for element in at.success]
    assert messages, "the return page should say something"
    assert not any("has been received" in message for message in messages)
    assert any("confirming your payment" in message for message in messages)


# Keys that hold something taken from the manuscript or from checks run on it.
DOCUMENT_KEYS = (
    "file_name", "file_type", "source_document", "failed_upload", "raw_text", "check_text",
    "extraction_quality", "source_kind", "math_issues", "findings", "citation_summary",
    "finding_feedback", "bib_name", "bib_text", "reference_results", "journal_requirements",
    "rewrite_items", "rewrite_accepted", "rewrite_section", "rewrite_note",
)  # fmt: skip


def test_new_document_clears_everything_derived_from_the_manuscript(app_test) -> None:
    """ACC-11: no manuscript-derived key keeps content after "New document"."""
    at = click(app_test().run(), "Try the sample paper")
    assert at.session_state.findings and at.session_state.citation_summary
    quoted = at.session_state.raw_text.split(".")[0].strip()
    assert len(quoted) > 20

    at.session_state["bib_name"] = "mine.bib"
    at.session_state["bib_text"] = "@article{key, title={Private title}}"
    reference = Reference(label="[1]", text=quoted, title=quoted)
    at.session_state["reference_results"] = [ReferenceResult(reference, "confirmed")]
    at.session_state["journal_requirements"] = {"name": "Custom", "abstract_words": 150}
    at.session_state["rewrite_section"] = quoted
    at.session_state["rewrite_note"] = quoted
    at.session_state["failed_upload"] = (("secret.docx", 10), "too_long", "secret.docx", 0)
    at.session_state["feedback_recorded"] = {"abc": True}
    at.session_state["jr_abstract"] = 150
    at.session_state["decision_1_0"] = "Use the rewrite"
    at.run()
    at.session_state["finding_feedback"] = {"abc": True}

    at = click(at, "New document")

    assert not at.exception
    for key in DOCUMENT_KEYS:
        assert not at.session_state[key], f"{key} still holds {at.session_state[key]!r}"
    state = at.session_state.filtered_state
    for key in ("feedback_recorded", "jr_abstract", "decision_1_0"):
        assert key not in state
    assert quoted not in repr(state)
    assert "Find the problems" in html_bodies(at)
