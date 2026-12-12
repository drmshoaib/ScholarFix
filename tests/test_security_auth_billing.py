"""Sign-in, the word allowance, rewrite charging and Stripe settlement.

The rewrite tests call ``app.run_rewrite`` in Streamlit's bare mode with the OpenAI call
replaced, so no request leaves the machine.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("SCHOLARFIX_DB_PATH", os.path.join(tempfile.mkdtemp(), "ledger.db"))

import pytest  # noqa: E402

import app  # noqa: E402
import config  # noqa: E402
from accounts.store import AccountStore, DatabaseUnavailable  # noqa: E402
from billing.plans import Plan  # noqa: E402
from billing.service import settle_checkouts, start_checkout, valid_session_id  # noqa: E402
from billing.stripe_gateway import (  # noqa: E402
    EXPIRED,
    OPEN,
    PAID,
    BillingError,
    CheckoutLink,
    CheckoutStatus,
    StripeGateway,
)
from feedback.rewrite import RewriteItem, rewrite_passages, words_to_charge  # noqa: E402

testing = pytest.importorskip("streamlit.testing.v1")

PLAN = Plan(id="pack_small", label="10,000 words", words=10_000, stripe_price_id="price_123")
PLANS = {PLAN.id: PLAN}
BUYER = "buyer@example.com"


# ---------------------------------------------------------------------------
# Sign-in and development mode
# ---------------------------------------------------------------------------


class FakeUser(dict):
    """Stands in for ``st.user`` with the claims of a signed-in visitor."""

    is_logged_in = True


def test_verified_google_email_signs_in(monkeypatch) -> None:
    monkeypatch.setattr(app, "DEV_MODE", False)
    monkeypatch.setattr(app.st, "user", FakeUser(email=BUYER, email_verified=True))

    assert app.current_email() == BUYER


def test_visitor_without_sign_in_has_no_account(monkeypatch) -> None:
    class SignedOut(dict):
        is_logged_in = False

    monkeypatch.setattr(app, "DEV_MODE", False)
    monkeypatch.setattr(app.st, "user", SignedOut(email=BUYER))

    assert app.current_email() is None


def test_unverified_email_is_not_accepted(monkeypatch) -> None:
    """SEC-9: accounts.identity.email_from_identity refuses ``email_verified: false``."""
    monkeypatch.setattr(app, "DEV_MODE", False)
    monkeypatch.setattr(app.st, "user", FakeUser(email=BUYER, email_verified=False))

    assert app.current_email() is None


def test_test_words_are_only_given_in_development_mode(tmp_path: Path, monkeypatch) -> None:
    store = AccountStore(tmp_path / "ledger.db")
    monkeypatch.setattr(app, "account_store", lambda: store)
    monkeypatch.setattr(app, "DEV_MODE", False)

    app.add_test_words()

    assert store.balance(app.DEV_EMAIL) == 0


def test_rewrite_needs_sign_in(tmp_path: Path, monkeypatch) -> None:
    import streamlit as st

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DEV_MODE", False)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    st.cache_resource.clear()
    at = testing.AppTest.from_file(str(app.__file__), default_timeout=30)
    at.session_state["file_name"] = "paper.tex"
    at.session_state["raw_text"] = "Introduction\n\nSome words about results."
    at.session_state["check_text"] = "\\section{Introduction} Some words about results."
    at.session_state["is_latex"] = True
    at.session_state["step_choice"] = "Improve"
    at.run()
    st.cache_resource.clear()

    assert not at.exception
    labels = [button.label for button in at.button]
    assert "Suggest a rewrite" not in labels
    assert "Sign in to continue" in labels
    assert "Add 5,000 test words" not in labels


# ---------------------------------------------------------------------------
# Rewrite charging
# ---------------------------------------------------------------------------

PARAGRAPH = " ".join(["word"] * 100) + "."
SECTION = "\n\n".join([PARAGRAPH] * 6)  # six 100-word paragraphs, 600 words


@pytest.fixture
def rewrite_harness(tmp_path: Path, monkeypatch):
    """``app.run_rewrite`` against a temporary ledger, with the OpenAI call replaced."""
    store = AccountStore(tmp_path / "ledger.db")
    store.add_words(BUYER, 1_000, "Purchase")
    app.init_session_state()
    monkeypatch.setitem(app.st.session_state, "is_latex", False)
    # Bare-mode session state outlives the test, so the rewrite it stores is put back after.
    for key in ("rewrite_items", "rewrite_accepted", "rewrite_section", "rewrite_note"):
        monkeypatch.setitem(app.st.session_state, key, app.st.session_state[key])
    monkeypatch.setattr(app, "account_store", lambda: store)
    monkeypatch.setattr(app, "current_email", lambda: BUYER)
    return store


def words_sent(passages) -> int:
    return sum(len(text.split()) for text, rewritable in passages if rewritable)


def checked(text: str) -> RewriteItem:
    """A rewrite that passed the checks, shaped as ``rewrite_passages`` returns one."""
    return RewriteItem(text, text + " Indeed.", words_charged=words_to_charge(text))


def timed_out(text: str) -> RewriteItem:
    """A passage whose request failed: kept as written, with ``failure`` set and no charge."""
    return RewriteItem(text, text, error="APITimeoutError", failure="service")


def test_overlapping_rewrites_cannot_exceed_the_balance(rewrite_harness, monkeypatch) -> None:
    """SEC-3: two tabs start a 600-word rewrite each on a 1,000-word balance.

    Before the fix the second tab passed the balance check while the first was waiting for
    OpenAI, and the first then paid only what was left: 1,200 words rewritten for 1,000. Now
    the first tab reserves its words before the call, so the second is refused.
    """
    store = rewrite_harness
    rewritten = []
    started = []
    warnings: list[str] = []

    def fake_rewrite(passages, **_kwargs):
        if not started:
            started.append(True)
            app.run_rewrite("Results", SECTION, "Neutral", "Specialists in my field", "Light")
        rewritten.append(words_sent(passages))
        return [checked(text) for text, _ in passages]

    monkeypatch.setattr(app, "rewrite_passages", fake_rewrite)
    monkeypatch.setattr(app.st, "warning", lambda body, *_a, **_k: warnings.append(str(body)))
    app.run_rewrite("Results", SECTION, "Neutral", "Specialists in my field", "Light")

    charged = 1_000 - store.balance(BUYER)
    assert rewritten == [600]  # the first tab only; both refused would give []
    assert charged == sum(rewritten) == 600
    assert warnings == [
        "This part is about 600 words and you have 400 left. "
        "Choose a shorter part, or add words from the menu at the top right."
    ]


def test_failed_passages_are_not_charged(rewrite_harness, monkeypatch) -> None:
    store = rewrite_harness

    def half_fails(passages, **_kwargs):
        return [
            timed_out(text) if index % 2 else checked(text)
            for index, (text, _) in enumerate(passages)
        ]

    monkeypatch.setattr(app, "rewrite_passages", half_fails)
    app.run_rewrite("Results", SECTION, "Neutral", "Specialists in my field", "Light")

    assert 1_000 - store.balance(BUYER) == 3 * 100


def test_reserved_words_come_back_when_the_rewrite_breaks(rewrite_harness, monkeypatch) -> None:
    store = rewrite_harness

    def broken(passages, **_kwargs):
        assert store.balance(BUYER) == 400  # 600 words are held while the request runs
        raise KeyError("a bug, not a service failure")

    monkeypatch.setattr(app, "rewrite_passages", broken)
    with pytest.raises(KeyError):
        app.run_rewrite("Results", SECTION, "Neutral", "Specialists in my field", "Light")

    assert store.balance(BUYER) == 1_000


def test_words_held_through_an_outage_are_returned_once(rewrite_harness, monkeypatch) -> None:
    store = rewrite_harness
    monkeypatch.setattr(
        app,
        "rewrite_passages",
        lambda passages, **_: [
            checked(text) if index == 0 else timed_out(text)
            for index, (text, _) in enumerate(passages)
        ],
    )
    release = store.release

    def database_down(*_args, **_kwargs):
        raise DatabaseUnavailable()

    monkeypatch.setattr(store, "release", database_down)
    app.run_rewrite("Results", SECTION, "Neutral", "Specialists in my field", "Light")
    assert store.balance(BUYER) == 400  # 600 reserved, 100 used, 500 not yet returned

    monkeypatch.setattr(store, "release", release)
    app.retry_pending_releases(store)
    app.retry_pending_releases(store)

    assert store.balance(BUYER) == 900
    assert not app.st.session_state.get("pending_releases")


def test_rewrite_is_refused_without_enough_words(rewrite_harness, monkeypatch) -> None:
    store = rewrite_harness
    store.charge(BUYER, 900, "Earlier rewrite")
    calls = []
    monkeypatch.setattr(app, "rewrite_passages", lambda *args, **kwargs: calls.append(1))

    app.run_rewrite("Results", SECTION, "Neutral", "Specialists in my field", "Light")

    assert calls == []
    assert store.balance(BUYER) == 100


def test_ledger_does_not_keep_manuscript_headings(rewrite_harness, monkeypatch) -> None:
    """SEC-14: ledger reasons are fixed phrases with counts, never the section's name."""
    store = rewrite_harness
    monkeypatch.setattr(
        app,
        "rewrite_passages",
        lambda passages, **_: [checked(text) for text, _ in passages],
    )

    label = "Outcomes of the confidential Trial XJ-7 (600 words)"
    app.run_rewrite(label, SECTION, "Neutral", "Specialists in my field", "Light")

    reasons = " ".join(entry.reason for entry in store.history(BUYER))
    assert "XJ-7" not in reasons


def test_charge_follows_the_length_of_the_text(rewrite_harness, monkeypatch) -> None:
    """SEC-6: 1,450 characters joined by commas were sent to OpenAI and charged as one word."""
    store = rewrite_harness
    sent = []

    def fake_rewrite(passages, **_kwargs):
        sent.extend(text for text, rewritable in passages if rewritable)
        return [checked(text) for text, _ in passages]

    monkeypatch.setattr(app, "rewrite_passages", fake_rewrite)
    app.run_rewrite("Results", ",".join(["word"] * 290) + ".", "Neutral",
                    "Specialists in my field", "Light")

    characters = sum(len(text) for text in sent)
    assert characters > 1_000
    assert 1_000 - store.balance(BUYER) >= characters // 10


def test_validated_rewrites_are_charged_by_length_when_words_are_few() -> None:
    """The real rewrite path charges text with few spaces by its length."""
    passage = ",".join(["word"] * 290) + "."

    class EchoClient:
        """Returns the passage with one word changed (an unchanged one is not charged)."""

        def __init__(self) -> None:
            self.chat = self
            self.completions = self

        def create(self, **kwargs):
            text = kwargs["messages"][-1]["content"].split("\n")[1]  # between the markers
            text = text.replace("word", "term", 1)
            message = type("M", (), {"content": text})
            return type("R", (), {"choices": [type("C", (), {"message": message})]})

    [item] = rewrite_passages([(passage, True)], client=EchoClient(), max_workers=1)

    assert not item.failure
    assert item.words_charged == words_to_charge(passage) == 145  # 1,450 characters


def test_rewrite_output_budget_follows_the_input() -> None:
    """SEC-6: a passage charged at eight words is not allowed 2,000 output tokens."""
    from feedback.ai_suggestions import suggest_rewording

    class Recorder:
        def __init__(self) -> None:
            self.kwargs = {}
            self.chat = self
            self.completions = self

        def create(self, **kwargs):
            self.kwargs = kwargs
            message = type("M", (), {"content": "Rewritten."})
            return type("R", (), {"choices": [type("C", (), {"message": message})]})

    client = Recorder()
    passage = "Eight short words that a reader can follow."
    suggest_rewording(passage, client=client)

    # The request uses max_completion_tokens, which replaced max_tokens in the OpenAI API.
    assert client.kwargs["max_completion_tokens"] <= 4 * len(passage)


# ---------------------------------------------------------------------------
# Stripe settlement
# ---------------------------------------------------------------------------


class FakeGateway:
    def __init__(self, states=None) -> None:
        self.states = states or {}
        self.looked_up: list[str] = []
        self.created = []

    def create_checkout(self, plan, email, success_url, cancel_url):
        self.created.append((success_url, cancel_url))
        return CheckoutLink(session_id="cs_test_new", url="https://checkout.stripe.com/x")

    def checkout_status(self, session_id):
        self.looked_up.append(session_id)
        if session_id not in self.states:
            raise BillingError("no such session")
        return self.states[session_id]


def test_replayed_return_links_credit_the_buyer_once(tmp_path: Path) -> None:
    """Each replay reaches the gateway with a pending checkout of its own, so a pass does
    not just mean that the pending list was empty."""
    store = AccountStore(tmp_path / "ledger.db")
    thief = "thief@example.com"
    paid, other, theirs = ("cs_test_" + letter * 24 for letter in "pot")
    store.add_pending_checkout(paid, BUYER, PLAN.id)
    store.add_pending_checkout(other, BUYER, PLAN.id)
    store.add_pending_checkout(theirs, thief, PLAN.id)
    gateway = FakeGateway({
        paid: CheckoutStatus(paid, PAID, BUYER, PLAN.id),
        other: CheckoutStatus(other, OPEN, BUYER, PLAN.id),
        theirs: CheckoutStatus(theirs, OPEN, thief, PLAN.id),
    })

    credited = [
        settle_checkouts(store, gateway, PLANS, email=BUYER, session_id=paid),
        settle_checkouts(store, gateway, PLANS, email=None, session_id=paid),
        settle_checkouts(store, gateway, PLANS, email=thief, session_id=paid),
        settle_checkouts(store, gateway, PLANS, email=BUYER, session_id=paid),
    ]

    assert credited == [10_000, 0, 0, 0]
    assert gateway.looked_up == [
        paid, other,  # the return: the session it names first, then the buyer's other one
        # signed out: nothing is read
        theirs,  # another account: only its own checkout, never the buyer's
        other,  # the buyer's replay: the paid session is settled and not read again
    ]
    assert store.balance(BUYER) == 10_000
    assert store.balance(thief) == 0


def test_checkout_return_addresses_come_from_configuration(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "ledger.db")
    gateway = FakeGateway()

    start_checkout(store, gateway, PLAN, BUYER, "https://app.example/")

    success_url, cancel_url = gateway.created[0]
    assert success_url == "https://app.example/?checkout=success&session_id={CHECKOUT_SESSION_ID}"
    assert cancel_url == "https://app.example/?checkout=cancelled"


@pytest.mark.parametrize(
    "session_id",
    ["../../v1/customers", "cs_test_a/../../x", "x" * 5_000, "cs_live_<script>"],
    ids=["path", "path-after-prefix", "very-long", "markup"],
)
def test_malformed_session_ids_are_not_looked_up(tmp_path: Path, session_id: str) -> None:
    """SEC-15: only an id in Stripe's form reaches the gateway."""
    store = AccountStore(tmp_path / "ledger.db")
    gateway = FakeGateway()

    settle_checkouts(store, gateway, PLANS, email=None, session_id=session_id)
    settle_checkouts(store, gateway, PLANS, email=BUYER, session_id=session_id)

    assert gateway.looked_up == []


def test_another_accounts_session_id_is_not_looked_up(tmp_path: Path) -> None:
    """SEC-15: a well-formed id from a return link is read only if this account started it."""
    store = AccountStore(tmp_path / "ledger.db")
    theirs, ours = "cs_test_" + "a" * 24, "cs_test_" + "b" * 24
    store.add_pending_checkout(theirs, "someone@example.com", PLAN.id)
    store.add_pending_checkout(ours, BUYER, PLAN.id)
    gateway = FakeGateway()

    settle_checkouts(store, gateway, PLANS, email=None, session_id=ours)
    settle_checkouts(store, gateway, PLANS, email=BUYER, session_id=theirs)

    assert gateway.looked_up == [ours]  # BUYER's own pending checkout, not the link's id


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("cs_test_a1B2c3D4e5F6g7H8", True),
        ("cs_live_" + "Z" * 200, True),
        ("cs_live_" + "Z" * 201, False),
        ("cs_test_short", False),
        ("cs_test_a1B2c3D4e5F6g7H8\n", False),
        ("cs_prod_a1B2c3D4e5F6g7H8", False),
        (None, False),
        (["cs_test_a1B2c3D4e5F6g7H8"], False),
    ],
)
def test_session_id_form(value, valid: bool) -> None:
    assert valid_session_id(value) is valid


class FakeStripe:
    """Replaces the stripe module: returns one scripted Checkout Session."""

    def __init__(self, session: dict) -> None:
        stripe = self

        class Session:
            @staticmethod
            def retrieve(session_id, api_key=None):
                return stripe.session

        self.session = session
        self.checkout = type("Checkout", (), {"Session": Session})


def test_open_checkout_stays_pending() -> None:
    gateway = StripeGateway("sk_test_x", client=FakeStripe({"status": "open"}))

    assert gateway.checkout_status("cs_test_1").state == OPEN


def test_completed_checkout_awaiting_payment_is_not_dropped() -> None:
    """SEC-16, delayed payments: a complete but unpaid session is processing, not expired."""
    session = {
        "status": "complete",
        "payment_status": "unpaid",
        "client_reference_id": BUYER,
        "metadata": {"plan_id": PLAN.id},
    }
    gateway = StripeGateway("sk_test_x", client=FakeStripe(session))

    assert gateway.checkout_status("cs_test_1").state != EXPIRED
