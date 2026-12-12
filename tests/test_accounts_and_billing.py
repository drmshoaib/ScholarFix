"""Tests for the word ledger, plans, the Stripe gateway and settlement.

Stripe is replaced by stand-ins throughout, so no test touches the network.
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from accounts.identity import hash_identity
from accounts.store import AccountStore, InsufficientBalance, open_store
from billing.plans import Plan, load_plans
from billing.service import settle_checkouts, start_checkout
from billing.stripe_gateway import (
    EXPIRED,
    OPEN,
    PAID,
    PROCESSING,
    BillingError,
    CheckoutLink,
    CheckoutStatus,
    StripeGateway,
)
from tests.postgres_support import (
    BACKENDS,
    TEST_DATABASE_URL,
    backend_factory,
    empty_postgres,
    needs_postgres,
)

PLAN = Plan(id="pack_small", label="10,000 words", words=10_000, stripe_price_id="price_123")
PLANS = {PLAN.id: PLAN}


# The PostgreSQL case runs only against a disposable database named by TEST_DATABASE_URL
# (see tests/postgres_support.py); its tables are emptied before each test.
@pytest.fixture(params=BACKENDS)
def store_factory(request, tmp_path: Path) -> Callable[[], AccountStore]:
    """Opens the same ledger afresh on each call, on each backend."""
    return backend_factory(request.param, tmp_path)


@pytest.fixture
def store(store_factory: Callable[[], AccountStore]) -> AccountStore:
    return store_factory()


class FakeGateway:
    """Stands in for StripeGateway with scripted checkout states."""

    def __init__(self, states: dict[str, CheckoutStatus] | None = None) -> None:
        self.states = states or {}
        self.created: list[tuple[str, str, str, str]] = []
        self.lookups: list[str] = []

    def create_checkout(self, plan, email, success_url, cancel_url):
        self.created.append((plan.id, email, success_url, cancel_url))
        return CheckoutLink(session_id="cs_new", url="https://checkout.example/cs_new")

    def checkout_status(self, session_id):
        self.lookups.append(session_id)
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


def test_reservation_holds_words_and_returns_the_unused_part_once(store: AccountStore) -> None:
    store.add_words("ada@example.com", 1000, "Top-up")

    reservation = store.reserve("ada@example.com", 600, "Rewrite (600 words reserved)")
    assert (reservation.words, reservation.balance) == (600, 400)
    with pytest.raises(InsufficientBalance) as refused:
        store.reserve("Ada@Example.com", 600, "Rewrite (600 words reserved)")
    assert (refused.value.needed, refused.value.available) == (600, 400)

    assert store.release("ada@example.com", reservation.id, 250, "Returned") == 650
    assert store.release("ada@example.com", reservation.id, 250, "Returned") == 650
    assert store.release("ada@example.com", reservation.id, 0, "Nothing") == 650
    assert [entry.delta for entry in store.history("ada@example.com")] == [250, -600, 1000]


def test_release_is_refused_for_another_account_or_too_many_words(store: AccountStore) -> None:
    store.add_words("ada@example.com", 1000, "Top-up")
    reservation = store.reserve("ada@example.com", 600, "Rewrite (600 words reserved)")

    for email, reservation_id, words in [
        ("bob@example.com", reservation.id, 10),
        ("ada@example.com", reservation.id, 601),
        ("ada@example.com", reservation.id, -5),
        ("ada@example.com", "not-a-reservation", 1),
    ]:
        with pytest.raises(ValueError):
            store.release(email, reservation_id, words, "Returned")
    with pytest.raises(ValueError):
        store.reserve("ada@example.com", 0, "Nothing")
    assert store.balance("ada@example.com") == 400
    assert store.balance("bob@example.com") == 0


def test_concurrent_reservations_never_overdraw(
    store_factory: Callable[[], AccountStore],
) -> None:
    store_factory().add_words("ada@example.com", 1000, "Top-up")
    results: list[int | str] = []
    start = threading.Barrier(6)

    def reserve() -> None:
        session = store_factory()
        start.wait()
        try:
            results.append(session.reserve("ada@example.com", 300, "Rewrite").balance)
        except InsufficientBalance:
            results.append("refused")

    threads = [threading.Thread(target=reserve) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(r for r in results if r != "refused") == [100, 400, 700]
    assert store_factory().balance("ada@example.com") == 100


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


def test_ledger_persists_between_store_instances(
    store_factory: Callable[[], AccountStore],
) -> None:
    store_factory().add_words("ada@example.com", 42, "Top-up")

    assert store_factory().balance("ada@example.com") == 42


def test_concurrent_charges_never_overdraw(store_factory: Callable[[], AccountStore]) -> None:
    store_factory().add_words("ada@example.com", 100, "Top-up")
    results: list[int | str] = []
    start = threading.Barrier(8)

    def charge() -> None:
        session = store_factory()  # each thread acts as a separate app session
        start.wait()
        try:
            results.append(session.charge("ada@example.com", 30, "Rewrite"))
        except InsufficientBalance:
            results.append("refused")

    threads = [threading.Thread(target=charge) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(r for r in results if r != "refused") == [10, 40, 70]
    assert results.count("refused") == 5
    assert store_factory().balance("ada@example.com") == 10


def test_concurrent_credits_with_one_ref_apply_once(
    store_factory: Callable[[], AccountStore],
) -> None:
    store_factory()
    results: list[bool] = []
    start = threading.Barrier(6)

    def credit() -> None:
        session = store_factory()
        start.wait()
        results.append(session.add_words("ada@example.com", 500, "Purchase", ref="stripe:cs_x"))

    threads = [threading.Thread(target=credit) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(True) == 1
    assert store_factory().balance("ada@example.com") == 500


def _run_together(*actions: Callable[[], object]) -> list[BaseException]:
    """Run the actions in threads started at once; returns what any of them raised."""
    start = threading.Barrier(len(actions))
    errors: list[BaseException] = []

    def run(action: Callable[[], object]) -> None:
        try:
            start.wait(timeout=30)
            action()
        except BaseException as exc:  # noqa: BLE001 - reported by the test
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(action,)) for action in actions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return errors


def test_a_refund_and_its_credit_at_once_never_leave_the_words(
    store_factory: Callable[[], AccountStore],
) -> None:
    """ACC-4 under concurrency: whichever commits first, the refund removes the words."""
    store_factory()
    email = "ada@example.com"
    for attempt in range(8):
        session_id, payment = f"cs_race_{attempt}", f"pi_race_{attempt}"
        errors = _run_together(
            lambda s=session_id, pi=payment: store_factory().credit_purchase(
                s, email, PLAN.id, PLAN.words, "Purchase", 900, "gbp", payment_intent=pi
            ),
            lambda pi=payment, n=attempt: store_factory().record_refund(
                pi, f"ch_race_{n}", 900, 900, True
            ),
        )
        assert errors == []
        record = store_factory().purchase(session_id)
        assert (record.status, record.refunded_words) == ("credited", PLAN.words), attempt
    assert store_factory().balance(email) == 0


def _with_default_isolation(url: str, level: str) -> str:
    """The database URL with the server's default isolation level for the session changed."""
    from urllib.parse import quote

    option = quote("-c default_transaction_isolation=" + level.replace(" ", "\\ "), safe="")
    return f"{url}{'&' if '?' in url else '?'}options={option}"


@needs_postgres
def test_charges_stay_serial_when_the_server_defaults_to_repeatable_read(
    tmp_path: Path,
) -> None:
    """The store states READ COMMITTED itself, so a server or role default cannot let a
    charge read a balance from before the previous charge committed."""
    import psycopg

    empty_postgres(tmp_path)
    url = _with_default_isolation(TEST_DATABASE_URL, "repeatable read")
    with psycopg.connect(url, autocommit=True) as connection:
        shown = connection.execute("SHOW default_transaction_isolation").fetchone()[0]
    assert shown == "repeatable read"  # otherwise this test would prove nothing

    open_store(url, tmp_path / "unused.db").add_words("ada@example.com", 100, "Top-up")
    results: list[int | str] = []

    def charge() -> None:
        try:
            results.append(open_store(url, tmp_path / "unused.db").charge(
                "ada@example.com", 30, "Rewrite"
            ))
        except InsufficientBalance:
            results.append("refused")

    assert _run_together(*([charge] * 8)) == []
    assert sorted(r for r in results if r != "refused") == [10, 40, 70]
    assert open_store(url, tmp_path / "unused.db").balance("ada@example.com") == 10


def test_open_store_defaults_to_sqlite(tmp_path: Path) -> None:
    for blank in (None, "", "   "):
        store = open_store(blank, tmp_path / "ledger.db")
        assert isinstance(store, AccountStore)
        assert store.backend == "sqlite"
    assert (tmp_path / "ledger.db").exists()


def test_open_store_refuses_other_databases_without_revealing_the_url(tmp_path: Path) -> None:
    for url in ("mysql://user:s3cret@db.example/ledger", "sqlite:///s3cret.db", "s3cret"):
        with pytest.raises(ValueError, match="postgresql://") as raised:
            open_store(url, tmp_path / "ledger.db")
        assert "s3cret" not in str(raised.value)


def test_open_store_explains_missing_psycopg(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "psycopg", None)  # makes "import psycopg" fail

    with pytest.raises(RuntimeError, match="psycopg") as raised:
        open_store("postgresql://user:s3cret@db.example/ledger", tmp_path / "ledger.db")
    assert "s3cret" not in str(raised.value)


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
    assert gateway.lookups == ["cs_1"]  # settled, so not read again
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
    assert sorted(gateway.lookups) == ["cs_old", "cs_open", "cs_unreadable"]
    assert store.pending_checkouts("ada@example.com") == ["cs_open", "cs_unreadable"]
    assert store.balance("ada@example.com") == 0


def test_settle_credits_the_buyer_not_the_visitor(store: AccountStore) -> None:
    session_id = "cs_test_" + "9" * 24
    store.add_pending_checkout(session_id, "ada@example.com", PLAN.id)
    paid = CheckoutStatus(session_id, PAID, "ada@example.com", PLAN.id)
    gateway = FakeGateway({session_id: paid})

    # Ada's return link opened by Mallory: not Mallory's checkout, so not looked up (SEC-15).
    assert settle_checkouts(store, gateway, PLANS, email="mallory@example.com",
                            session_id=session_id) == 0
    assert gateway.lookups == []
    assert store.balance("mallory@example.com") == 0
    assert settle_checkouts(store, gateway, PLANS, email="ada@example.com") == 10_000
    assert gateway.lookups == [session_id]
    assert store.balance("ada@example.com") == 10_000
    assert store.balance("mallory@example.com") == 0


def test_settle_ignores_unknown_plan(store: AccountStore) -> None:
    """The paid session is read from Stripe, and its unknown plan credits nothing."""
    session_id = "cs_test_" + "2" * 24
    store.add_pending_checkout(session_id, "ada@example.com", "retired")
    paid = CheckoutStatus(session_id, PAID, "ada@example.com", "retired")
    gateway = FakeGateway({session_id: paid})

    assert settle_checkouts(store, gateway, PLANS, email="ada@example.com",
                            session_id=session_id) == 0
    assert gateway.lookups == [session_id]
    assert store.balance("ada@example.com") == 0
    assert store.is_credited(session_id) is False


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


# --- purchase records and accounts, on both backends ------------------------------------


def test_schema_is_at_the_latest_version(store: AccountStore) -> None:
    from accounts.migrations import LATEST_VERSION

    assert store.schema_version() == LATEST_VERSION
    assert store.migrate() == []


def test_start_checkout_records_an_open_purchase(store: AccountStore) -> None:
    start_checkout(store, FakeGateway(), PLAN, "Ada@Example.com", "https://app.example")

    record = store.purchase("cs_new")
    assert (record.email, record.plan_id, record.words, record.status) == (
        "ada@example.com", PLAN.id, PLAN.words, "open"
    )


def test_purchase_credit_is_once_only_and_final(store: AccountStore) -> None:
    store.record_checkout_started("cs_p", "ada@example.com", PLAN.id, PLAN.words)

    assert store.credit_purchase("cs_p", "ada@example.com", PLAN.id, PLAN.words, "P", 900, "gbp")
    assert not store.credit_purchase("cs_p", "ada@example.com", PLAN.id, PLAN.words, "P")
    assert store.set_purchase_status("cs_p", "expired") == "credited"
    assert store.balance("ada@example.com") == PLAN.words
    assert store.is_credited("cs_p") and not store.is_credited("cs_other")


def test_concurrent_purchase_credits_apply_once_on_each_backend(
    store_factory: Callable[[], AccountStore],
) -> None:
    store_factory().record_checkout_started("cs_c", "ada@example.com", PLAN.id, 500)
    results: list[bool] = []
    start = threading.Barrier(6)

    def credit() -> None:
        session = store_factory()
        start.wait()
        results.append(session.credit_purchase("cs_c", "ada@example.com", PLAN.id, 500, "P"))

    threads = [threading.Thread(target=credit) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(True) == 1
    assert store_factory().balance("ada@example.com") == 500


def test_trial_is_not_given_again_after_the_account_is_deleted(store: AccountStore) -> None:
    """SEC-11: the grant is recorded under the salted hash, which deletion keeps."""
    ada, bob = hash_identity("ada@example.com", "salt"), hash_identity("bob@example.com", "salt")
    assert store.ensure_trial("Ada@Example.com", 1000, ada) is True
    assert store.ensure_trial("ada@example.com", 1000, ada) is False

    store.delete_account("ada@example.com", ada)

    assert store.ensure_trial("ada@example.com", 1000, ada) is False
    assert store.balance("ada@example.com") == 0
    assert store.ensure_trial("bob@example.com", 1000, bob) is True
    rows = store.query("SELECT email_hash FROM trial_grants ORDER BY email_hash")
    assert sorted(row[0] for row in rows) == sorted([ada, bob])  # codes only, no address


def test_trial_given_before_the_grant_record_existed_is_not_given_again(
    store: AccountStore,
) -> None:
    """An account whose trial predates trial_grants gets its record on sign-in or deletion."""
    ada, bob = hash_identity("ada@example.com", "salt"), hash_identity("bob@example.com", "salt")
    assert store.ensure_trial("ada@example.com", 1000) is True  # as the older code did
    assert store.ensure_trial("bob@example.com", 1000) is True

    assert store.ensure_trial("ada@example.com", 1000, ada) is False  # signs in: recorded
    store.delete_account("ada@example.com", ada)
    store.delete_account("bob@example.com", bob)  # deleted without signing in again first

    for email, digest in (("ada@example.com", ada), ("bob@example.com", bob)):
        assert store.ensure_trial(email, 1000, digest) is False
        assert store.balance(email) == 0


def test_deleting_an_account_without_a_trial_leaves_the_trial_available(
    store: AccountStore,
) -> None:
    ada = hash_identity("ada@example.com", "salt")
    store.touch_account("ada@example.com")

    store.delete_account("ada@example.com", ada)

    assert store.ensure_trial("ada@example.com", 1000, ada) is True


def test_refund_removes_unspent_words_once_on_each_backend(store: AccountStore) -> None:
    """SEC-16: the refund is recorded on the purchase and only unspent words are removed."""
    store.credit_purchase("cs_r", "ada@example.com", PLAN.id, PLAN.words, "P", 900, "gbp",
                          payment_intent="pi_r")
    store.charge("ada@example.com", 4_000, "Rewrite")

    first = store.record_refund("pi_r", "ch_r", 900, 900, True)
    again = store.record_refund("pi_r", "ch_r", 900, 900, True)

    assert (first.words_removed, first.refunded_words, first.new) == (6_000, 10_000, True)
    assert (again.words_removed, again.new) == (0, False)
    assert store.balance("ada@example.com") == 0
    assert store.purchase("cs_r").refunded_amount == 900
    assert store.record_refund("pi_other", "ch_x", 900, 900, True) is None


def test_a_refund_before_the_credit_is_applied_with_it_on_each_backend(
    store: AccountStore,
) -> None:
    """ACC-4: a refund that matches no credited purchase is kept and applied with the credit."""
    assert store.record_refund("pi_e", "ch_e", 900, 300, False) is None
    assert store.record_refund("pi_e", "ch_e", 900, 900, True) is None
    assert store.record_refund("pi_e", "ch_e", 900, 300, False) is None  # late, smaller
    assert store.refunded_before_credit("pi_e") and not store.refunded_before_credit("pi_x")
    assert store.balance("ada@example.com") == 0

    assert store.credit_purchase("cs_e", "ada@example.com", PLAN.id, PLAN.words, "P", 900,
                                 "gbp", payment_intent="pi_e") is True
    assert not store.credit_purchase("cs_e", "ada@example.com", PLAN.id, PLAN.words, "P",
                                     payment_intent="pi_e")

    assert store.balance("ada@example.com") == 0
    assert [entry.delta for entry in store.history("ada@example.com")] == [-PLAN.words, PLAN.words]
    record = store.purchase("cs_e")
    assert (record.status, record.refunded_amount, record.refunded_words) == (
        "credited", 900, PLAN.words
    )
    assert not store.refunded_before_credit("pi_e")  # applied
    again = store.record_refund("pi_e", "ch_e", 900, 900, True)
    assert (again.words_removed, again.new) == (0, False)


def test_delete_account_on_each_backend(store: AccountStore) -> None:
    store.touch_account("ada@example.com")
    store.ensure_trial("ada@example.com", 1000)
    store.record_usage("ada@example.com", 10, "gpt-4o", 20, 30, 40)
    store.insert_event("sign_in", "hash-ada", None, "{}")
    store.insert_feedback("k", "clarity", "low", True, "hash-ada", None)
    store.credit_purchase("cs_kept", "ada@example.com", PLAN.id, PLAN.words, "P", 900, "gbp")

    store.delete_account("ada@example.com", "hash-ada")

    assert store.balance("ada@example.com") == 0
    assert store.purchase("cs_kept").email == "deleted:hash-ada"
    for table in ("accounts", "usage", "events", "finding_feedback"):
        assert store.query(f"SELECT COUNT(*) FROM {table}") == [(0,)]


def test_settle_keeps_a_checkout_whose_payment_is_still_clearing(store: AccountStore) -> None:
    store.add_pending_checkout("cs_slow", "ada@example.com", PLAN.id)
    clearing = CheckoutStatus("cs_slow", PROCESSING, "ada@example.com", PLAN.id)

    assert settle_checkouts(store, FakeGateway({"cs_slow": clearing}), PLANS,
                            email="ada@example.com") == 0
    assert store.pending_checkouts("ada@example.com") == ["cs_slow"]
    assert store.purchase("cs_slow").status == "processing"


def test_gateway_treats_a_completed_unpaid_session_as_processing() -> None:
    clearing = {"payment_status": "unpaid", "status": "complete", "client_reference_id": "a@b.co",
                "metadata": {"plan_id": "pack_small"}}

    assert StripeGateway("k", client=FakeStripe(clearing)).checkout_status("cs_4").state == (
        PROCESSING
    )
