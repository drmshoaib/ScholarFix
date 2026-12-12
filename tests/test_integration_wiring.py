"""How the workstreams meet in app.py: analytics, feedback keys, the ledger reason, database
outages and the sign-in hand-over.

AppTest runs the real app. Analytics is replaced by a recorder where a test looks at what the
app sent, and by the real store where it checks what analytics keeps. No test calls OpenAI,
Crossref or Stripe.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import tempfile
from types import SimpleNamespace

import pytest

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

# An absolute path: newer Streamlit resolves a relative one against this file.
APP_SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")

import accounts.auth  # noqa: E402
import accounts.store  # noqa: E402
import analytics  # noqa: E402
import app as app_module  # noqa: E402
import config  # noqa: E402
import handover  # noqa: E402
from accounts.store import DatabaseUnavailable, open_store  # noqa: E402
from feedback.findings import Finding, Quote  # noqa: E402
from feedback.rewrite import rewrite_passages  # noqa: E402

TIMEOUT = 60
EMAIL = "author@example.org"
SECRET = "Quantum Zebra Heading"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """A throwaway ledger, a signed-out visitor and fresh caches for every test."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DEV_MODE", False)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(config, "ADMIN_EMAILS", frozenset())
    monkeypatch.setattr(app_module, "DEV_MODE", False)
    st.cache_resource.clear()
    st.cache_data.clear()
    yield
    analytics.reset()
    st.cache_resource.clear()


@pytest.fixture
def sent(monkeypatch):
    """Replace the analytics calls with recorders: ``sent.events``, ``.usage``, ``.feedback``."""
    record = SimpleNamespace(events=[], usage=[], feedback=[])
    monkeypatch.setattr(
        analytics, "track",
        lambda event, user_email=None, **props: record.events.append((event, user_email, props)),
    )
    monkeypatch.setattr(analytics, "record_usage", lambda *args: record.usage.append(args))
    monkeypatch.setattr(
        analytics, "record_finding_feedback", lambda *args: record.feedback.append(args)
    )
    return record


def names(record) -> list[str]:
    return [event[0] for event in record.events]


def start(dev: bool = False) -> AppTest:
    if dev:
        config.DEV_MODE = True
    return AppTest.from_file(APP_SCRIPT, default_timeout=TIMEOUT).run()


def button(at: AppTest, label: str):
    return next(b for b in at.button if b.label == label)


def warnings(at: AppTest) -> str:
    return " ".join(str(w.value) for w in at.warning)


# ---------------------------------------------------------------------------
# Finding feedback
# ---------------------------------------------------------------------------


def test_feedback_key_ignores_digits_and_is_sixteen_hex_characters() -> None:
    few = Finding("medium", "Clarity", "2 acronyms never spelled out")
    many = Finding("medium", "Clarity", "117 acronyms never spelled out")
    other = Finding("high", "Clarity", "2 acronyms never spelled out")

    key = app_module.analytics_finding_key(few)

    assert key == app_module.analytics_finding_key(many)
    assert key != app_module.analytics_finding_key(other)
    assert re.fullmatch(r"[0-9a-f]{16}", key)
    expected = hashlib.sha256(b"Clarity|medium|# acronyms never spelled out").hexdigest()[:16]
    assert key == expected


def test_feedback_sends_no_title_detail_or_quote(sent, monkeypatch) -> None:
    monkeypatch.setattr(app_module, "st", SimpleNamespace(session_state={}))
    monkeypatch.setattr(app_module, "current_email", lambda: EMAIL)
    finding = Finding(
        "low", "Clarity", f"3 sentences in {SECRET}", detail=f"Detail about {SECRET}",
        quotes=(Quote(f"A quote from {SECRET}", SECRET),), suggestion=SECRET,
    )

    app_module.record_finding_feedback(finding, True)

    assert len(sent.feedback) == 1
    key, category, severity, useful, email = sent.feedback[0]
    assert (category, severity, useful, email) == ("Clarity", "low", True, EMAIL)
    assert re.fullmatch(r"[0-9a-f]{16}", key)
    assert SECRET.lower() not in json.dumps(sent.feedback).lower()
    assert sent.events == []  # the feedback record is the only analytics call


def test_each_choice_is_recorded_once_and_a_change_is_recorded_again(
    sent, monkeypatch
) -> None:
    monkeypatch.setattr(app_module, "st", SimpleNamespace(session_state={}))
    monkeypatch.setattr(app_module, "current_email", lambda: None)
    finding = Finding("low", "Clarity", "3 long sentences")
    other = Finding("low", "Clarity", "4 long sentences")

    app_module.record_finding_feedback(finding, True)
    app_module.record_finding_feedback(finding, True)  # same choice again
    assert [call[3] for call in sent.feedback] == [True]

    app_module.record_finding_feedback(finding, False)  # changed
    app_module.record_finding_feedback(finding, False)
    assert [call[3] for call in sent.feedback] == [True, False]

    app_module.record_finding_feedback(other, True)  # a different finding of the same kind
    assert len(sent.feedback) == 3
    assert app_module.st.session_state["finding_feedback"][app_module.finding_key(finding)] is False


def test_feedback_buttons_reach_the_analytics_store(sent) -> None:
    at = start()
    button(at, "Try the sample paper").click().run()
    next(b for b in at.button if (b.key or "").startswith("useful_")).click().run()

    assert not at.exception
    assert len(sent.feedback) == 1
    assert at.session_state["finding_feedback"]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def test_landing_view_is_recorded_once_per_session(sent) -> None:
    at = start()
    at.run()
    button(at, "Try the sample paper").click().run()
    button(at, "New document").click().run()  # back on the landing page, same session
    assert at.session_state["raw_text"] == ""

    assert names(sent).count("landing_view") == 1

    start()  # a new session counts again
    assert names(sent).count("landing_view") == 2


def test_report_ok_carries_counts_from_the_stored_findings(sent) -> None:
    at = start()
    button(at, "Try the sample paper").click().run()
    assert not at.exception

    findings = at.session_state["findings"]
    by_severity = {s: sum(f.severity == s for f in findings) for s in ("high", "medium", "low")}
    upload = next(props for name, _, props in sent.events if name == "upload")
    report = next(props for name, _, props in sent.events if name == "report_ok")

    assert upload["file_type"] == "sample" and upload["size_kb"] >= 1
    assert report == {
        "file_type": "sample",
        "findings": len(findings),
        "words": len(at.session_state["raw_text"].split()),
        **by_severity,
    }
    assert "extract_failed" not in names(sent)


def test_report_ok_properties_survive_the_analytics_filter(tmp_path) -> None:
    at = start()
    store = open_store(None, tmp_path / "ledger.db")
    button(at, "Try the sample paper").click().run()
    analytics.flush()

    rows = {
        event: json.loads(props)
        for event, props in store.query("SELECT event, props FROM events ORDER BY id")
    }
    assert set(rows) >= {"landing_view", "upload", "report_ok"}
    assert set(rows["report_ok"]) == {"file_type", "findings", "high", "medium", "low", "words"}
    assert rows["upload"]["file_type"] == "sample"


def test_extract_failed_names_the_file_type_and_never_the_file(sent) -> None:
    at = start()
    at.file_uploader[0].upload("My secret thesis.pdf", b"this is not a pdf").run()

    assert not at.exception
    assert not at.session_state["raw_text"]
    assert ("extract_failed", None, {"file_type": "pdf", "error": "unreadable"}) in sent.events
    upload = next(props for name, _, props in sent.events if name == "upload")
    assert upload == {"file_type": "pdf", "size_kb": 0}
    assert "secret" not in json.dumps(sent.events).lower()
    assert "report_ok" not in names(sent)


def test_a_failed_file_is_counted_once_however_often_the_page_reruns(sent) -> None:
    at = start()
    at.file_uploader[0].upload("broken.pdf", b"this is not a pdf").run()
    at.run()
    at.run()

    assert names(sent).count("extract_failed") == 1
    assert names(sent).count("upload") == 1


def test_unknown_file_types_are_counted_as_other(sent, monkeypatch) -> None:
    # The uploader refuses other extensions, but a hand-over could still carry one.
    text = ("We study the mixing of salt in a small estuary using a simple model. " * 4).encode()
    token = handover.stash("notes.txt", text)
    monkeypatch.setattr(handover, "token_from_cookies", lambda _cookies: token)

    at = start()

    assert not at.exception
    uploads = [props for name, _, props in sent.events if name == "upload"]
    assert uploads == [{"file_type": "other", "size_kb": 0}]
    assert "notes" not in json.dumps(sent.events)


# ---------------------------------------------------------------------------
# The ledger reason and database outages in run_rewrite
# ---------------------------------------------------------------------------

PARAGRAPHS = [
    "The first paragraph is very long and has enough words to count as prose.",
    "The second paragraph is very long and has enough words to count as prose.",
]
TEXT = "\n\n".join(PARAGRAPHS)
PASSAGE_RE = re.compile(r"<<<PASSAGE (\w+)>>>\n(.*)\n<<<END \1>>>", flags=re.DOTALL)


class FakeState(dict):
    __getattr__ = dict.__getitem__

    def __setattr__(self, name, value) -> None:
        self[name] = value


class FakeStreamlit:
    def __init__(self) -> None:
        self.session_state = FakeState(
            is_latex=False, rewrite_items=[], rewrite_accepted=[], rewrite_section="",
            rewrite_note="", rewrite_run=0,
        )
        self.shown: list[tuple[str, str]] = []

    def __getattr__(self, name: str):
        if name in ("warning", "error", "info", "caption"):
            return lambda text, *_a, **_k: self.shown.append((name, text))
        raise AttributeError(name)

    def progress(self, *_args, **_kwargs):
        return SimpleNamespace(progress=lambda *_a, **_k: None, empty=lambda: None)


class FakeClient:
    def __init__(self) -> None:
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        passage = PASSAGE_RE.search(kwargs["messages"][-1]["content"]).group(2)
        message = SimpleNamespace(content=passage.replace("very ", ""))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=500, completion_tokens=30),
        )


@pytest.fixture
def rewrite(monkeypatch, tmp_path, sent):
    store = open_store(None, tmp_path / "rewrite.db")
    store.add_words(EMAIL, 1000, "test credit")
    fake = FakeStreamlit()
    client = FakeClient()
    monkeypatch.setattr(app_module, "st", fake)
    monkeypatch.setattr(app_module, "current_email", lambda: EMAIL)
    monkeypatch.setattr(app_module, "account_store", lambda: store)
    monkeypatch.setattr(
        app_module, "rewrite_passages",
        functools.partial(rewrite_passages, client=client, max_workers=1),
    )

    def run(label: str = f"{SECRET} (40 words)") -> None:
        app_module.run_rewrite(label, TEXT, "Neutral", "Specialists in my field", "Moderate")

    return SimpleNamespace(store=store, st=fake, client=client, run=run, sent=sent,
                           monkeypatch=monkeypatch)


def test_ledger_reason_holds_the_word_count_and_no_section_text(rewrite) -> None:
    rewrite.run()

    reasons = [entry.reason for entry in rewrite.store.history(EMAIL, 5)]
    entry = rewrite.store.history(EMAIL, 1)[0]
    assert entry.delta == -sum(len(p.split()) for p in PARAGRAPHS)
    assert entry.reason == f"Rewrite ({-entry.delta:,} words)"
    assert not any(SECRET.lower() in reason.lower() for reason in reasons)
    # Nothing sent to analytics holds the section label either.
    everything = json.dumps([rewrite.sent.events, rewrite.sent.usage]).lower()
    assert SECRET.lower() not in everything
    ok = next(props for name, _, props in rewrite.sent.events if name == "rewrite_ok")
    assert ok["words_charged"] == -entry.delta and ok["paragraphs"] == 2
    assert rewrite.sent.usage[0][:3] == (EMAIL, -entry.delta, config.OPENAI_MODEL)
    assert names(rewrite.sent) == ["rewrite_attempt", "rewrite_ok"]


def test_usage_is_recorded_when_the_service_fails(rewrite) -> None:
    import httpx
    import openai

    def refuse(**_kwargs):
        rewrite.client.calls += 1
        request = httpx.Request("POST", "https://openai.invalid/v1/chat/completions")
        raise openai.APITimeoutError(request=request)

    rewrite.client.chat.completions.create = refuse
    rewrite.run()

    assert rewrite.store.balance(EMAIL) == 1000
    assert ("error", app_module.REWRITE_FAILED) in rewrite.st.shown
    failed = next(props for name, _, props in rewrite.sent.events if name == "rewrite_failed")
    assert failed["error"] in {"service", "stopped"}
    assert "rewrite_ok" not in names(rewrite.sent)


def test_balance_check_outage_pauses_rewriting_without_a_request(rewrite) -> None:
    def down(_email):
        raise DatabaseUnavailable()

    rewrite.monkeypatch.setattr(rewrite.store, "balance", down)
    rewrite.run()

    assert rewrite.client.calls == 0
    kind, text = rewrite.st.shown[0]
    assert kind == "warning" and "rewriting is paused" in text
    assert names(rewrite.sent) == []


def test_charge_outage_still_shows_the_rewrite(rewrite) -> None:
    """An outage after the request still shows the rewrite (SEC-3 changed the charge).

    The words are reserved before the request, so the outage now hits the return of the
    words held for the paragraph that failed, not the charge. The rewrite is no longer free:
    the customer pays for the paragraph that was rewritten, and the held words come back once
    the database answers.
    """
    import httpx
    import openai

    create = rewrite.client.chat.completions.create

    def second_times_out(**kwargs):
        if "second paragraph" in kwargs["messages"][-1]["content"]:
            request = httpx.Request("POST", "https://openai.invalid/v1/chat/completions")
            raise openai.APITimeoutError(request=request)
        return create(**kwargs)

    def down(*_args, **_kwargs):
        raise DatabaseUnavailable()

    rewrite.client.chat.completions.create = second_times_out
    release = rewrite.store.release
    rewrite.monkeypatch.setattr(rewrite.store, "release", down)
    rewrite.run()

    first, second = (len(paragraph.split()) for paragraph in PARAGRAPHS)
    session = rewrite.st.session_state
    assert [item.failure for item in session.rewrite_items] == ["", "service"]
    assert "could not be updated" in session.rewrite_note
    assert ("caption", app_module.RESERVED_NOT_RETURNED) in rewrite.st.shown
    assert rewrite.store.balance(EMAIL) == 1000 - first - second
    usage = rewrite.sent.usage[0]
    assert usage[1] == first  # only the rewritten paragraph is charged
    ok = next(props for name, _, props in rewrite.sent.events if name == "rewrite_ok")
    assert ok["words_charged"] == first

    rewrite.monkeypatch.setattr(rewrite.store, "release", release)
    app_module.retry_pending_releases(rewrite.store)
    assert rewrite.store.balance(EMAIL) == 1000 - first


# ---------------------------------------------------------------------------
# Database outages in the app
# ---------------------------------------------------------------------------


def break_database(monkeypatch, error: Exception) -> None:
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(accounts.store, "open_store", fail)


def test_landing_page_survives_an_unavailable_database(monkeypatch) -> None:
    break_database(monkeypatch, DatabaseUnavailable())

    at = start()

    assert not at.exception
    assert at.file_uploader
    button(at, "Try the sample paper")


def test_landing_page_survives_an_unexpected_account_error(monkeypatch) -> None:
    break_database(monkeypatch, RuntimeError("secret detail"))

    at = start()

    assert not at.exception
    assert at.file_uploader
    assert "account service" in warnings(at)
    assert "secret detail" not in warnings(at)


def test_report_and_improve_step_survive_an_unavailable_database(monkeypatch) -> None:
    break_database(monkeypatch, DatabaseUnavailable())
    at = start(dev=True)
    button(at, "Try the sample paper").click().run()

    assert not at.exception
    assert at.session_state["file_name"] == app_module.SAMPLE_NAME
    assert at.session_state["findings"]

    button(at, "2. Improve the writing").click().run()

    assert not at.exception
    assert "account service" in " ".join(str(e.value) for e in at.error)


def test_account_menu_failure_is_logged_by_type_only(monkeypatch, caplog) -> None:
    break_database(monkeypatch, RuntimeError("secret detail"))

    with caplog.at_level("ERROR"):
        at = start(dev=True)

    assert not at.exception
    assert at.file_uploader
    assert "secret detail" not in caplog.text
    assert "RuntimeError" in caplog.text


# ---------------------------------------------------------------------------
# The sign-in hand-over
# ---------------------------------------------------------------------------


@pytest.fixture
def sign_in(monkeypatch):
    """Capture what start_sign_in stashes and replace st.login, with sign-in configured."""
    calls = SimpleNamespace(stashed=[], tokens=[], login=0)
    real_stash = handover.stash

    def spy(name, data, label=None):
        token = real_stash(name, data, label)
        calls.stashed.append((name, data, label))
        calls.tokens.append(token)
        return token

    def login(*_args, **_kwargs):
        calls.login += 1

    monkeypatch.setattr(handover, "stash", spy)
    monkeypatch.setattr(handover, "COOKIE_SETTLE_SECONDS", 0)
    monkeypatch.setattr(st, "login", login)
    monkeypatch.setattr(accounts.auth, "auth_configured", lambda: True)
    yield calls
    for token in calls.tokens:
        handover.claim(token)


def html(at: AppTest) -> str:
    return " ".join(element.proto.body for element in at.get("html"))


def test_signing_in_stashes_the_sample_paper(sign_in) -> None:
    at = start()
    button(at, "Try the sample paper").click().run()
    assert at.session_state["source_document"][2] == app_module.SAMPLE_NAME
    button(at, "2. Improve the writing").click().run()
    assert "Your manuscript stays open while you sign in." in html(at)
    assert "upload your manuscript again" not in html(at)

    button(at, "Sign in to continue").click().run()

    assert not at.exception
    assert sign_in.login == 1
    assert sign_in.stashed == [
        (app_module.SAMPLE_PATH.name, app_module.SAMPLE_PATH.read_bytes(), "Sample paper")
    ]
    assert f"{handover.COOKIE_NAME}={sign_in.tokens[0]}" in html(at)


def test_signing_in_stashes_an_uploaded_file_and_it_comes_back(sign_in, monkeypatch) -> None:
    text = (
        b"We study the mixing of salt in a small estuary using a simple model. "
        b"The model has two layers and three parameters that we estimate from data. "
        b"The results agree with earlier work on similar systems, as shown below."
    )
    at = start()
    at.file_uploader[0].upload("paper.tex", text).run()
    assert at.session_state["source_document"] == ("paper.tex", text, None)
    button(at, "2. Improve the writing").click().run()

    button(at, "Sign in to continue").click().run()

    assert sign_in.stashed == [("paper.tex", text, None)]
    assert sign_in.login == 1

    # The browser comes back with the cookie: a new session opens the same file.
    monkeypatch.setattr(handover, "token_from_cookies", lambda _cookies: sign_in.tokens[0])
    back = start()
    assert not back.exception
    assert back.session_state["file_name"] == "paper.tex"
    assert back.session_state["raw_text"].startswith("We study the mixing")
    assert handover.claim(sign_in.tokens[0]) is None  # single use


def test_nothing_is_stashed_without_an_open_document(sign_in) -> None:
    at = start()
    button(at, "Sign in").click().run()

    assert not at.exception
    assert sign_in.stashed == []
    assert sign_in.login == 1


def toasts(at: AppTest) -> list[str]:
    return [toast.value for toast in at.toast]


def errors(at: AppTest) -> str:
    return " ".join(str(error.value) for error in at.error)


def test_sign_in_without_auth_settings_is_reported_in_a_toast(sign_in, monkeypatch) -> None:
    monkeypatch.setattr(accounts.auth, "auth_configured", lambda: False)
    at = start()
    button(at, "Try the sample paper").click().run()

    button(at, "Sign in").click().run()

    assert not at.exception
    assert sign_in.login == 0
    assert sign_in.stashed == []  # nothing to carry across a redirect that cannot happen
    assert toasts(at) == [app_module.SIGN_IN_UNAVAILABLE]
    # Not as an inline message in the header, where it pushed the logo and menu out of line.
    assert app_module.SIGN_IN_UNAVAILABLE not in errors(at)


def test_a_failing_sign_in_is_reported_in_a_toast_and_drops_the_stash(
    sign_in, monkeypatch
) -> None:
    def broken_login(*_args, **_kwargs):
        raise RuntimeError("incomplete [auth] block")

    monkeypatch.setattr(st, "login", broken_login)
    at = start()
    button(at, "Try the sample paper").click().run()

    button(at, "Sign in").click().run()

    assert not at.exception
    assert toasts(at) == [app_module.SIGN_IN_UNAVAILABLE]
    assert app_module.SIGN_IN_UNAVAILABLE not in errors(at)
    assert len(sign_in.tokens) == 1
    assert handover.claim(sign_in.tokens[0]) is None  # already claimed when sign-in failed


def test_source_document_is_cleared_with_the_document_and_unused_when_signed_in() -> None:
    at = start()
    button(at, "Try the sample paper").click().run()
    assert at.session_state["source_document"]
    button(at, "New document").click().run()
    assert at.session_state["source_document"] is None

    signed_in = start(dev=True)
    button(signed_in, "Try the sample paper").click().run()
    assert signed_in.session_state["source_document"] is None
