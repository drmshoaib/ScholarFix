"""Logs and object representations must not carry manuscript text or secrets."""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import types

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import pytest  # noqa: E402

import app  # noqa: E402
from billing.stripe_gateway import StripeGateway  # noqa: E402
from feedback.ai_suggestions import RewriteError, suggest_rewording  # noqa: E402

MARKER = "UNPUBLISHED-RESULT-7731"
FILE_NAME = "Jane_Doe_confidential_trial_draft.docx"


@pytest.fixture
def session():
    app.init_session_state()


def logged_text(caplog) -> str:
    return "\n".join(
        record.getMessage() + (record.exc_text or "") for record in caplog.records
    ) + caplog.text


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("paper.docx", b"PK\x03\x04" + MARKER.encode() * 50),
        ("paper.pdf", b"%PDF-1.7\n" + MARKER.encode() * 50),
        ("paper.docx", b"not a zip " + MARKER.encode()),
    ],
)
def test_failed_extraction_logs_no_manuscript_text(caplog, session, name, data) -> None:
    caplog.set_level(logging.DEBUG)

    assert app.load_document(name, data) is False

    assert caplog.records, "the failure should still be logged"
    assert MARKER not in logged_text(caplog)


def test_failed_extraction_logs_no_file_name(caplog, session) -> None:
    """SEC-13: only the extension and the exception type are logged."""
    caplog.set_level(logging.DEBUG)

    app.load_document(FILE_NAME, b"not a zip file")

    assert "Jane_Doe" not in logged_text(caplog)


def test_failed_rewrite_logs_no_passage_text(caplog) -> None:
    class FailingClient:
        def __init__(self) -> None:
            self.chat = self
            self.completions = self

        def create(self, **_kwargs):
            raise RuntimeError("Error code: 500 - upstream unavailable")

    caplog.set_level(logging.DEBUG)

    passage = f"Our {MARKER} shows a large effect in all groups."
    with pytest.raises(RewriteError):
        suggest_rewording(passage, client=FailingClient())

    assert MARKER not in logged_text(caplog)


def test_database_url_is_hidden_from_repr(monkeypatch) -> None:
    from accounts import store

    # Real psycopg always has both exception classes; the store catches them.
    fake_psycopg = types.SimpleNamespace(
        connect=lambda *args, **kwargs: None,
        OperationalError=type("OperationalError", (Exception,), {}),
        InterfaceError=type("InterfaceError", (Exception,), {}),
    )
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)
    dialect = store._PostgresDialect("postgresql://ledger:pa55-w0rd-xyz@db.example/ledger")

    assert "pa55-w0rd-xyz" not in repr(dialect)
    assert "pa55-w0rd-xyz" not in str(dialect)


def test_stripe_key_is_hidden_from_repr() -> None:
    gateway = StripeGateway("sk_test_not_a_real_key_123", client=object())

    assert "not_a_real_key" not in repr(gateway)
    assert "not_a_real_key" not in str(gateway)
