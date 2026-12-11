"""Tests for the word ledger, plans, the Stripe gateway and settlement.

Stripe is replaced by stand-ins throughout, so no test touches the network.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from accounts.store import AccountStore, InsufficientBalance
from billing.plans import Plan, load_plans
from billing.service import settle_checkouts, start_checkout
from billing.stripe_gateway import (
    EXPIRED,
    OPEN,
    PAID,
    BillingError,
    CheckoutLink,
    CheckoutStatus,
    StripeGateway,
)

PLAN = Plan(id="pack_small", label="10,000 words", words=10_000, stripe_price_id="price_123")
PLANS = {PLAN.id: PLAN}


@pytest.fixture
def store(tmp_path: Path) -> AccountStore:
    return AccountStore(tmp_path / "nested" / "ledger.db")


class FakeGateway:
    """Stands in for StripeGateway with scripted checkout states."""

    def __init__(self, states: dict[str, CheckoutStatus] | None = None) -> None:
        self.states = states or {}
        self.created: list[tuple[str, str, str, str]] = []

    def create_checkout(self, plan, email, success_url, cancel_url):
        self.created.append((plan.id, email, success_url, cancel_url))
        return CheckoutLink(session_id="cs_new", url="https://checkout.example/cs_new")

    def checkout_status(self, session_id):
        if session_id not in self.states:
            raise BillingError("no such session")
        return self.states[session_id]


def test_trial_is_granted_once_and_emails_are_normalised(store: AccountStore) -> None:
    assert store.ensure_trial("Ada@Example.com", 1000) is True
    assert store.ensure_trial(" ada@example.com ", 1000) is False
    assert store.balance("ADA@example.com") == 1000
    assert store.ensure_trial("bob@example.com", 0) is False
    assert store.balance("bob@example.com") == 0


def test_charge_deducts_and_refuses_overdraft(store: AccountStore) -> None:
    store.add_words("ada@example.com", 500, "Top-up")

    assert store.charge("ada@example.com", 200, "Rewrite: Abstract") == 300
    with pytest.raises(InsufficientBalance):
        store.charge("ada@example.com", 301, "Rewrite: Introduction")
    assert store.balance("ada@example.com") == 300
    assert store.charge("ada@example.com", 0, "Nothing") == 300


def test_referenced_credit_is_applied_once(store: AccountStore) -> None:
    assert store.add_words("ada@example.com", 100, "Purchase", ref="stripe:cs_1") is True
    assert store.add_words("ada@example.com", 100, "Purchase", ref="stripe:cs_1") is False
    assert store.balance("ada@example.com") == 100
    with pytest.raises(ValueError):
        store.add_words("ada@example.com", 0, "Nothing")


def test_history_is_newest_first(store: AccountStore) -> None:
    store.add_words("ada@example.com", 500, "Top-up")
    store.charge("ada@example.com", 120, "Rewrite: Abstract")

    history = store.history("ada@example.com")

    assert [(entry.delta, entry.reason) for entry in history] == [
        (-120, "Rewrite: Abstract"),
        (500, "Top-up"),
    ]


def test_ledger_persists_between_store_instances(tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    AccountStore(path).add_words("ada@example.com", 42, "Top-up")

    assert AccountStore(path).balance("ada@example.com") == 42


def test_load_plans_skips_bad_entries_and_flags_placeholders(tmp_path: Path) -> None:
    path = tmp_path / "plans.json"
    path.write_text(
        json.dumps(
            [
                {"id": "a", "label": "A", "words": 100, "stripe_price_id": "price_real"},
                {"id": "b", "label": "B", "words": 100, "stripe_price_id": "price_REPLACE_ME"},
                {"id": "c", "label": "C", "words": 0, "stripe_price_id": "price_real"},
                {"id": "d", "label": "D"},
            ]
        )
    )

    plans = load_plans(path)

    assert list(plans) == ["a", "b"]
    assert plans["a"].configured and not plans["b"].configured
    assert load_plans(tmp_path / "missing.json") == {}

    shipped = load_plans(Path(__file__).resolve().parents[1] / "assets" / "billing_plans.json")
    assert shipped and not any(plan.configured for plan in shipped.values())


def test_start_checkout_records_pending_session(store: AccountStore) -> None:
    gateway = FakeGateway()

    url = start_checkout(store, gateway, PLAN, "ada@example.com", "https://app.example/")

    assert url == "https://checkout.example/cs_new"
    assert store.pending_checkouts("ada@example.com") == ["cs_new"]
    _plan, _email, success_url, cancel_url = gateway.created[0]
    assert success_url == (
        "https://app.example/?checkout=success&session_id={CHECKOUT_SESSION_ID}"
    )
    assert cancel_url == "https://app.example/?checkout=cancelled"


def test_settle_credits_paid_checkout_once(store: AccountStore) -> None:
    store.add_pending_checkout("cs_1", "ada@example.com", PLAN.id)
    gateway = FakeGateway({"cs_1": CheckoutStatus("cs_1", PAID, "ada@example.com", PLAN.id)})

    assert settle_checkouts(store, gateway, PLANS, email="ada@example.com") == 10_000
    assert settle_checkouts(store, gateway, PLANS, email="ada@example.com") == 0
    assert settle_checkouts(store, gateway, PLANS, session_id="cs_1") == 0
    assert store.balance("ada@example.com") == 10_000
    assert store.pending_checkouts("ada@example.com") == []
    assert store.history("ada@example.com")[0].reason == "Purchase: 10,000 words"


def test_settle_leaves_open_and_drops_expired(store: AccountStore) -> None:
    store.add_pending_checkout("cs_open", "ada@example.com", PLAN.id)
    store.add_pending_checkout("cs_old", "ada@example.com", PLAN.id)
    store.add_pending_checkout("cs_unreadable", "ada@example.com", PLAN.id)
    gateway = FakeGateway(
        {
            "cs_open": CheckoutStatus("cs_open", OPEN, "ada@example.com", PLAN.id),
            "cs_old": CheckoutStatus("cs_old", EXPIRED, "ada@example.com", PLAN.id),
        }
    )

    assert settle_checkouts(store, gateway, PLANS, email="ada@example.com") == 0
    assert store.pending_checkouts("ada@example.com") == ["cs_open", "cs_unreadable"]
    assert store.balance("ada@example.com") == 0


def test_settle_credits_the_buyer_not_the_visitor(store: AccountStore) -> None:
    gateway = FakeGateway({"cs_9": CheckoutStatus("cs_9", PAID, "ada@example.com", PLAN.id)})

    settle_checkouts(store, gateway, PLANS, email="mallory@example.com", session_id="cs_9")

    assert store.balance("ada@example.com") == 10_000
    assert store.balance("mallory@example.com") == 0


def test_settle_ignores_unknown_plan(store: AccountStore) -> None:
    gateway = FakeGateway({"cs_2": CheckoutStatus("cs_2", PAID, "ada@example.com", "retired")})

    assert settle_checkouts(store, gateway, PLANS, session_id="cs_2") == 0
    assert store.balance("ada@example.com") == 0


class FakeStripe:
    """Minimal stand-in for the stripe module."""

    def __init__(self, session: dict | None = None, price: dict | None = None) -> None:
        self.calls: list[dict] = []
        outer = self

        class Session:
            @staticmethod
            def create(**kwargs):
                outer.calls.append(kwargs)
                return {"id": "cs_test_1", "url": "https://checkout.stripe.test/cs_test_1"}

            @staticmethod
            def retrieve(session_id, **kwargs):
                if session is None:
                    raise RuntimeError("No such checkout.session")
                return session

        class Price:
            @staticmethod
            def retrieve(price_id, **kwargs):
                return price

        self.checkout = SimpleNamespace(Session=Session)
        self.Price = Price


def test_gateway_creates_payment_checkout() -> None:
    client = FakeStripe()
    gateway = StripeGateway("sk_test_x", client=client)

    link = gateway.create_checkout(PLAN, "ada@example.com", "https://a/s", "https://a/c")
    gateway.create_checkout(PLAN, "dev@localhost", "https://a/s", "https://a/c")

    assert link == CheckoutLink("cs_test_1", "https://checkout.stripe.test/cs_test_1")
    first, second = client.calls
    assert first["mode"] == "payment"
    assert first["line_items"] == [{"price": "price_123", "quantity": 1}]
    assert first["client_reference_id"] == "ada@example.com"
    assert first["customer_email"] == "ada@example.com"
    assert first["metadata"] == {"plan_id": "pack_small"}
    assert first["api_key"] == "sk_test_x"
    assert "customer_email" not in second


def test_gateway_reads_checkout_state() -> None:
    paid = {
        "payment_status": "paid",
        "status": "complete",
        "client_reference_id": "ada@example.com",
        "metadata": {"plan_id": "pack_small"},
    }
    as_object = SimpleNamespace(
        payment_status="unpaid", status="open", client_reference_id=None, metadata=None
    )

    assert StripeGateway("k", client=FakeStripe(paid)).checkout_status("cs_1") == CheckoutStatus(
        "cs_1", PAID, "ada@example.com", "pack_small"
    )
    assert StripeGateway("k", client=FakeStripe(as_object)).checkout_status("cs_2").state == OPEN
    lapsed = {"payment_status": "unpaid", "status": "expired"}
    assert StripeGateway("k", client=FakeStripe(lapsed)).checkout_status("cs_3").state == EXPIRED
    with pytest.raises(BillingError):
        StripeGateway("k", client=FakeStripe()).checkout_status("cs_missing")


def test_gateway_formats_prices() -> None:
    pounds = StripeGateway("k", client=FakeStripe(price={"currency": "gbp", "unit_amount": 900}))
    yen = StripeGateway("k", client=FakeStripe(price={"currency": "jpy", "unit_amount": 1500}))

    assert pounds.price_label("price_1") == "9.00 GBP"
    assert yen.price_label("price_2") == "1,500 JPY"
