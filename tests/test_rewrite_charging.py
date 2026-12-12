"""Tests that ``app.run_rewrite`` charges only for rewrites that passed the checks.

Streamlit is replaced by a small recorder, the ledger is a real SQLite file in a temporary
folder, and a fake client stands in for OpenAI.
"""

from __future__ import annotations

import functools
import os
import re
import tempfile
from types import SimpleNamespace

import pytest

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

openai = pytest.importorskip("openai")
httpx = pytest.importorskip("httpx")

import app  # noqa: E402
from accounts.store import open_store  # noqa: E402
from feedback.rewrite import rewrite_passages  # noqa: E402

EMAIL = "author@example.org"
PASSAGE_RE = re.compile(r"<<<PASSAGE (\w+)>>>\n(.*)\n<<<END \1>>>", flags=re.DOTALL)
PARAGRAPHS = [
    "The first paragraph is very long and has enough words to count as prose.",
    "The second paragraph is very long and reports a flow of 5 m/s at the mouth.",
    "The third paragraph is very long and has enough words to count as prose.",
]
TEXT = "\n\n".join(PARAGRAPHS)
WORDS = [len(paragraph.split()) for paragraph in PARAGRAPHS]


class State(dict):
    """Session state with attribute access, like ``st.session_state``."""

    __getattr__ = dict.__getitem__

    def __setattr__(self, name, value) -> None:
        self[name] = value


class FakeStreamlit:
    """Records what run_rewrite shows instead of drawing it."""

    def __init__(self) -> None:
        self.session_state = State(
            is_latex=False,
            rewrite_items=[],
            rewrite_accepted=[],
            rewrite_section="",
            rewrite_note="",
            rewrite_run=0,
        )
        self.shown: list[tuple[str, str]] = []

    def _record(self, kind: str):
        return lambda text, *_args, **_kwargs: self.shown.append((kind, text))

    def __getattr__(self, name: str):
        if name in ("warning", "error", "info", "caption"):
            return self._record(name)
        raise AttributeError(name)

    def progress(self, *_args, **_kwargs):
        return SimpleNamespace(progress=lambda *_a, **_k: None, empty=lambda: None)


class Client:
    """A fake OpenAI client: ``respond(passage, call_number)`` gives the reply text or raises."""

    def __init__(self, respond) -> None:
        self.respond = respond
        self.calls = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls += 1
        passage = PASSAGE_RE.search(kwargs["messages"][-1]["content"]).group(2)
        text = self.respond(passage, self.calls)
        message = SimpleNamespace(content=text)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=500, completion_tokens=30),
        )


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch, tmp_path):
    store = open_store(None, tmp_path / "ledger.db")
    fake = FakeStreamlit()
    monkeypatch.setattr(app, "st", fake)
    monkeypatch.setattr(app, "current_email", lambda: EMAIL)
    monkeypatch.setattr(app, "account_store", lambda: store)

    def run(respond, balance: int = 1000) -> Client:
        store.add_words(EMAIL, balance, "test credit")
        client = Client(respond)
        monkeypatch.setattr(
            app,
            "rewrite_passages",
            functools.partial(rewrite_passages, client=client, max_workers=1),
        )
        app.run_rewrite("Introduction (40 words)", TEXT, "Neutral", "Specialists in my field",
                        "Moderate")
        return client

    return SimpleNamespace(store=store, st=fake, run=run)


def tidy(passage: str) -> str:
    return passage.replace("very ", "")


def test_only_checked_rewrites_are_charged(harness) -> None:
    def respond(passage, _number):
        return passage.replace("5 m/s", "6 m/s") if "5 m/s" in passage else tidy(passage)

    client = harness.run(respond)

    assert client.calls == 4  # the second paragraph was tried twice
    assert harness.store.balance(EMAIL) == 1000 - WORDS[0] - WORDS[2]
    items = harness.st.session_state.rewrite_items
    assert [item.failure for item in items] == ["", "number", ""]
    assert harness.st.session_state.rewrite_accepted == [True, False, True]
    note = harness.st.session_state.rewrite_note
    assert "1 paragraph was kept as written and not charged." in note
    assert f"{WORDS[0] + WORDS[2]:,} words used" in note


def test_paragraphs_returned_unchanged_are_not_charged(harness) -> None:
    """ACC-13: the words reserved for a paragraph that comes back unchanged go back."""

    def respond(passage, _number):
        return passage if passage.startswith("The second") else tidy(passage)

    harness.run(respond)

    assert harness.store.balance(EMAIL) == 1000 - WORDS[0] - WORDS[2]
    items = harness.st.session_state.rewrite_items
    assert [item.failure for item in items] == ["", "", ""]
    assert [item.words_charged for item in items] == [WORDS[0], 0, WORDS[2]]
    released = harness.store.history(EMAIL, 1)[0]
    assert released.delta == WORDS[1]
    note = harness.st.session_state.rewrite_note
    assert "1 paragraph needed no changes and was not charged." in note
    assert f"{WORDS[0] + WORDS[2]:,} words used" in note


def test_a_rewrite_that_changes_nothing_uses_no_words(harness) -> None:
    harness.run(lambda passage, _number: passage)

    assert harness.store.balance(EMAIL) == 1000
    assert not [shown for shown in harness.st.shown if shown[0] == "error"]
    note = harness.st.session_state.rewrite_note
    assert "3 paragraphs needed no changes and were not charged." in note
    assert "0 words used; 1,000 left." in note
    assert harness.st.session_state.rewrite_accepted == [False, False, False]


@pytest.fixture
def limited(harness, monkeypatch: pytest.MonkeyPatch):
    """Two uncharged requests an hour; usage is recorded in the harness's store."""
    import analytics
    import config

    monkeypatch.setattr(config, "UNCHARGED_REWRITES_PER_HOUR", 2)
    analytics.configure(harness.store, "test-salt-for-limits", synchronous=True)
    yield harness
    analytics.reset()


def rejected(passage, _number):
    """A reply that changes a number, so every attempt is rejected."""
    return passage.replace("5 m/s", "6 m/s").replace("first", "1st").replace("third", "3rd")


def test_uncharged_requests_are_limited_per_account_per_hour(limited) -> None:
    """ACC-7: requests that end with nothing charged are limited, and a reload keeps count."""
    limited.run(rejected)
    limited.run(lambda passage, _number: passage)  # unchanged: charged nothing either
    assert limited.store.query(
        "SELECT words_charged FROM usage WHERE email = ?", (EMAIL,)
    ) == [(0,), (0,)]
    balance = limited.store.balance(EMAIL)

    limited.st.session_state.update(rewrite_items=[], rewrite_note="")  # as after a reload
    client = limited.run(rejected, balance=1)

    assert client.calls == 0
    kind, text = limited.st.shown[-1]
    assert kind == "warning" and "paused" in text and "No words have been used" in text
    assert limited.store.balance(EMAIL) == balance + 1
    assert limited.store.history(EMAIL, 1)[0].reason == "test credit"  # nothing reserved
    assert not limited.st.session_state.rewrite_items


def test_the_limit_counts_only_this_account_and_the_last_hour(limited) -> None:
    for email in ("other@example.org", EMAIL):
        limited.store.record_usage(email, 0, "gpt-4o", 10, 10, 10)
    with limited.store._connection() as connection:  # one of the two is from yesterday
        connection.execute(
            "UPDATE usage SET created_at = '2020-01-01 00:00:00' WHERE email = ?", (EMAIL,)
        )
    limited.store.record_usage(EMAIL, 0, "gpt-4o", 10, 10, 10)
    limited.store.record_usage(EMAIL, 40, "gpt-4o", 10, 10, 10)  # charged: not counted

    client = limited.run(lambda passage, _number: tidy(passage))

    assert client.calls == 3
    assert limited.store.uncharged_rewrites(EMAIL) == 1


def test_charged_requests_are_never_limited(limited) -> None:
    for _ in range(3):
        client = limited.run(lambda passage, _number: tidy(passage))
        assert client.calls == 3

    assert limited.store.uncharged_rewrites(EMAIL) == 0


def test_insufficient_credit_sends_nothing(harness) -> None:
    client = harness.run(lambda passage, _number: tidy(passage), balance=10)

    assert client.calls == 0
    assert harness.store.balance(EMAIL) == 10
    assert harness.st.shown[0][0] == "warning"
    assert not harness.st.session_state.rewrite_items


def test_exhausted_quota_shows_unavailable_and_charges_nothing(harness) -> None:
    def respond(*_):
        request = httpx.Request("POST", "https://openai.invalid/v1/chat/completions")
        body = {"message": "quota", "type": "insufficient_quota", "code": "insufficient_quota"}
        response = httpx.Response(429, request=request, json={"error": body})
        raise openai.RateLimitError("Error code: 429", response=response, body=body)

    client = harness.run(respond)

    assert client.calls == 1
    assert harness.store.balance(EMAIL) == 1000
    assert ("error", app.REWRITE_UNAVAILABLE) in harness.st.shown
    assert not harness.st.session_state.rewrite_items


def test_timeout_midway_charges_finished_paragraphs_only(harness) -> None:
    def respond(passage, number):
        if number >= 2:
            request = httpx.Request("POST", "https://openai.invalid/v1/chat/completions")
            raise openai.APITimeoutError(request=request)
        return tidy(passage)

    harness.run(respond)

    assert harness.store.balance(EMAIL) == 1000 - WORDS[0]
    items = harness.st.session_state.rewrite_items
    assert [item.failure for item in items] == ["", "service", "stopped"]
    assert "stopped responding" in harness.st.session_state.rewrite_note
