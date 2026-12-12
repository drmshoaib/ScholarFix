"""Stripe webhook verification and handling, the shared credit path, and reconciliation.

No test calls Stripe: payloads are signed locally with the documented scheme.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from accounts.store import AccountStore, DatabaseUnavailable
from billing.plans import Plan
from billing.service import (
    CREDITED,
    DUPLICATE,
    MISSING_EMAIL,
    UNKNOWN_PLAN,
    apply_checkout,
    reconcile_checkouts,
    settle_checkouts,
)
from billing.stripe_gateway import (
    PAID,
    PROCESSING,
    BillingError,
    StripeGateway,
    checkout_state,
    status_from_session,
    stripe_key_problem,
)
from billing.webhook import (
    SignatureError,
    handle_event,
    process_webhook,
    sign_payload,
    verify_signature,
)
from tests.postgres_support import BACKENDS, backend_factory

SECRET = "whsec_test_secret_for_unit_tests"
PLAN = Plan(id="pack_small", label="10,000 words", words=10_000, stripe_price_id="price_123")
FREE = Plan(id="pack_free", label="Free pack", words=500, stripe_price_id="price_free")
PLANS = {PLAN.id: PLAN, FREE.id: FREE}
EMAIL = "ada@example.com"


@pytest.fixture(params=BACKENDS)
def store_factory(request, tmp_path: Path) -> Callable[[], AccountStore]:
    """Opens the same ledger afresh on each call, on SQLite and (in CI) on PostgreSQL."""
    return backend_factory(request.param, tmp_path)


@pytest.fixture
def store(store_factory: Callable[[], AccountStore]) -> AccountStore:
    return store_factory()


def session(
    session_id: str = "cs_1",
    payment_status: str = "paid",
    status: str = "complete",
    email: str | None = EMAIL,
    plan_id: str | None = PLAN.id,
    amount_total: int | None = 900,
    payment_intent: str | None = None,
) -> dict:
    return {
        "id": session_id,
        "object": "checkout.session",
        "payment_status": payment_status,
        "status": status,
        "client_reference_id": email,
        "metadata": {"plan_id": plan_id} if plan_id else {},
        "amount_total": amount_total,
        "currency": "gbp",
        "customer_details": {"email": "typed-on-stripe@example.org"},
        "payment_intent": payment_intent or f"pi_{session_id}",
    }


def charge(
    payment_intent: str = "pi_cs_1",
    amount_refunded: int = 900,
    amount: int = 900,
    charge_id: str = "ch_1",
) -> dict:
    """A Charge as a ``charge.refunded`` event carries it; amount_refunded is cumulative."""
    return {
        "id": charge_id,
        "object": "charge",
        "payment_intent": payment_intent,
        "amount": amount,
        "amount_refunded": amount_refunded,
        "refunded": amount_refunded >= amount,
        "currency": "gbp",
    }


def event(event_type: str, obj: dict, livemode: bool = False, event_id: str = "evt_1") -> dict:
    return {
        "id": event_id,
        "object": "event",
        "type": event_type,
        "livemode": livemode,
        "data": {"object": obj},
    }


def post(store, body: dict | bytes, secret: str = SECRET, header: str | None = None, **kwargs):
    payload = body if isinstance(body, bytes) else json.dumps(body).encode()
    header = sign_payload(payload, secret) if header is None else header
    return process_webhook(payload, header, SECRET, lambda: store, PLANS, **kwargs)


# --- signature -------------------------------------------------------------------------


def test_signature_matches_the_documented_scheme() -> None:
    payload = b'{"id":"evt_1"}'
    timestamp = 1_765_000_000
    expected = hmac.new(
        SECRET.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()

    assert sign_payload(payload, SECRET, timestamp) == f"t={timestamp},v1={expected}"
    assert verify_signature(payload, f"t={timestamp},v1={expected}", SECRET, now=timestamp) == (
        timestamp
    )


def test_any_one_of_several_v1_signatures_is_accepted() -> None:
    payload = b"{}"
    now = 1_765_000_000
    good = sign_payload(payload, SECRET, now).split("v1=")[1]
    header = f"t={now},v1={'0' * 64},v0=legacy,v1={good}"

    assert verify_signature(payload, header, SECRET, now=now) == now


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "v1=abc",
        "t=notanumber,v1=abc",
        "t=1765000000",
        "t=1765000000,v1=" + "0" * 64,
        "t=1765000000,v0=" + "0" * 64,
    ],
)
def test_bad_signatures_are_refused(header) -> None:
    with pytest.raises(SignatureError):
        verify_signature(b"{}", header, SECRET, now=1_765_000_000)


def test_signature_with_another_secret_or_a_changed_body_is_refused() -> None:
    now = 1_765_000_000
    header = sign_payload(b'{"amount":1}', SECRET, now)

    with pytest.raises(SignatureError):
        verify_signature(b'{"amount":1}', header, "whsec_other", now=now)
    with pytest.raises(SignatureError):
        verify_signature(b'{"amount":2}', header, SECRET, now=now)
    with pytest.raises(SignatureError):
        verify_signature(b'{"amount":1}', header, "", now=now)


def test_stale_and_future_timestamps_are_refused() -> None:
    now = 1_765_000_000
    payload = b"{}"

    assert verify_signature(payload, sign_payload(payload, SECRET, now - 299), SECRET, now=now)
    with pytest.raises(SignatureError, match="tolerance"):
        verify_signature(payload, sign_payload(payload, SECRET, now - 301), SECRET, now=now)
    with pytest.raises(SignatureError, match="tolerance"):
        verify_signature(payload, sign_payload(payload, SECRET, now + 301), SECRET, now=now)


# --- webhook handling ------------------------------------------------------------------


def test_paid_checkout_is_credited_once_however_often_it_arrives(store) -> None:
    store.record_checkout_started("cs_1", EMAIL, PLAN.id, PLAN.words)
    body = event("checkout.session.completed", session())

    first = post(store, body)
    second = post(store, body)

    assert (first.status, first.reason) == (200, CREDITED)
    assert (second.status, second.reason) == (200, DUPLICATE)
    assert store.balance(EMAIL) == 10_000
    assert store.balance("typed-on-stripe@example.org") == 0
    record = store.purchase("cs_1")
    assert (record.status, record.amount_total, record.currency) == ("credited", 900, "gbp")
    assert store.pending_checkouts(EMAIL) == []


def test_unpaid_completion_waits_and_async_success_credits(store) -> None:
    store.record_checkout_started("cs_a", EMAIL, PLAN.id, PLAN.words)
    unpaid = session("cs_a", payment_status="unpaid")

    result = post(store, event("checkout.session.completed", unpaid))
    assert (result.status, result.reason) == (200, "processing")
    assert store.balance(EMAIL) == 0
    assert store.purchase("cs_a").status == "processing"
    assert store.pending_checkouts(EMAIL) == ["cs_a"]

    result = post(store, event("checkout.session.async_payment_succeeded", session("cs_a")))
    assert result.reason == CREDITED
    assert store.balance(EMAIL) == 10_000


def test_async_failure_is_recorded_and_never_credited(store) -> None:
    store.record_checkout_started("cs_f", EMAIL, PLAN.id, PLAN.words)
    unpaid = session("cs_f", payment_status="unpaid")

    post(store, event("checkout.session.completed", unpaid))
    result = post(store, event("checkout.session.async_payment_failed", unpaid))

    assert (result.status, result.reason) == (200, "failed")
    assert store.purchase("cs_f").status == "failed"
    assert store.pending_checkouts(EMAIL) == []
    assert store.balance(EMAIL) == 0


def test_events_out_of_order_cannot_undo_a_credit(store) -> None:
    store.record_checkout_started("cs_o", EMAIL, PLAN.id, PLAN.words)

    # The success arrives before the older "completed, unpaid" snapshot.
    succeeded = event("checkout.session.async_payment_succeeded", session("cs_o"))
    assert post(store, succeeded).reason == CREDITED
    late = post(store, event("checkout.session.completed", session("cs_o", "unpaid")))
    expired = post(store, event("checkout.session.expired", session("cs_o", "unpaid", "expired")))

    assert late.status == expired.status == 200
    assert store.purchase("cs_o").status == "credited"
    assert store.balance(EMAIL) == 10_000


def test_expired_checkout_is_closed_without_credit(store) -> None:
    store.record_checkout_started("cs_x", EMAIL, PLAN.id, PLAN.words)

    result = post(store, event("checkout.session.expired", session("cs_x", "unpaid", "expired")))

    assert (result.status, result.reason) == (200, "expired")
    assert store.purchase("cs_x").status == "expired"
    assert store.pending_checkouts(EMAIL) == []
    assert store.balance(EMAIL) == 0


def test_webhook_credits_a_checkout_the_app_never_recorded(store) -> None:
    result = post(store, event("checkout.session.completed", session("cs_new")))

    assert result.reason == CREDITED
    assert store.balance(EMAIL) == 10_000
    assert store.purchase("cs_new").plan_id == PLAN.id


def test_unknown_plan_and_missing_email_are_acknowledged_but_not_credited(store) -> None:
    unknown = post(store, event("checkout.session.completed", session("cs_u", plan_id="retired")))
    no_email = post(store, event("checkout.session.completed", session("cs_m", email=None)))

    assert (unknown.status, unknown.reason) == (200, UNKNOWN_PLAN)
    assert (no_email.status, no_email.reason) == (200, MISSING_EMAIL)
    assert store.query("SELECT COUNT(*) FROM ledger") == [(0,)]


def test_sessions_from_other_products_are_ignored(store) -> None:
    result = post(store, event("checkout.session.completed", session("cs_other", plan_id=None)))

    assert (result.status, result.reason) == (200, "not_ours")
    assert store.query("SELECT COUNT(*) FROM purchases") == [(0,)]


# --- refunds (SEC-16) -------------------------------------------------------------------


def credited_purchase(store, spent: int = 0) -> None:
    store.record_checkout_started("cs_1", EMAIL, PLAN.id, PLAN.words)
    assert post(store, event("checkout.session.completed", session())).reason == CREDITED
    if spent:
        store.charge(EMAIL, spent, "Rewrite")


def test_the_payment_intent_is_kept_with_the_purchase(store) -> None:
    credited_purchase(store)

    assert store.purchase("cs_1").payment_intent == "pi_cs_1"
    expanded = status_from_session({**session(), "payment_intent": {"id": "pi_x", "amount": 9}})
    assert expanded.payment_intent == "pi_x"


def test_full_refund_removes_the_unspent_words_once(store) -> None:
    credited_purchase(store, spent=2_500)
    body = event("charge.refunded", charge())

    first = post(store, body)
    again = post(store, body)

    assert (first.status, first.reason) == (200, "refunded")
    assert (again.status, again.reason) == (200, DUPLICATE)
    assert store.balance(EMAIL) == 0  # 7,500 unspent words removed, the 2,500 spent are not
    assert store.history(EMAIL)[0].reason == "Refund: 7,500 unused words removed"
    record = store.purchase("cs_1")
    assert (record.status, record.refunded_amount, record.refunded_words) == (
        "credited", 900, 10_000
    )


def test_partial_refunds_remove_words_in_proportion(store) -> None:
    credited_purchase(store)
    store.add_words(EMAIL, 1_000, "Free trial")

    third = post(store, event("charge.refunded", charge(amount_refunded=300)))
    assert third.reason == "refunded"
    assert store.balance(EMAIL) == 11_000 - 3_333  # a third of the pack, rounded down

    rest = post(store, event("charge.refunded", charge(amount_refunded=900)))
    late = post(store, event("charge.refunded", charge(amount_refunded=300)))  # out of order

    assert rest.reason == "refunded" and late.reason == DUPLICATE
    assert store.balance(EMAIL) == 1_000
    assert store.purchase("cs_1").refunded_words == 10_000


def test_a_refund_never_takes_the_balance_below_zero(store) -> None:
    credited_purchase(store, spent=10_000)

    result = post(store, event("charge.refunded", charge()))

    assert result.reason == "refunded"
    assert store.balance(EMAIL) == 0
    assert store.history(EMAIL)[0].reason == "Rewrite"  # nothing to remove, no ledger row
    assert store.purchase("cs_1").refunded_words == 10_000


def test_a_refund_for_a_deleted_account_is_recorded_without_a_ledger_entry(store) -> None:
    credited_purchase(store)
    store.delete_account(EMAIL, "abc123")

    result = post(store, event("charge.refunded", charge()))

    assert result.reason == "refunded"
    assert store.query("SELECT COUNT(*) FROM ledger") == [(0,)]
    assert store.purchase("cs_1").refunded_amount == 900


def test_a_refund_of_an_unknown_payment_is_acknowledged_and_changes_nothing(store) -> None:
    credited_purchase(store)

    unknown = post(store, event("charge.refunded", charge(payment_intent="pi_elsewhere")))
    no_charge = post(store, event("charge.refunded", {"object": "charge"}))

    assert (unknown.status, unknown.reason) == (200, "unknown payment")
    assert no_charge.status == 400
    assert store.balance(EMAIL) == 10_000


# --- refunds that arrive before the credit (ACC-4) ---------------------------------------

REFUNDED_BEFORE_CREDIT = "refunded before credit"


class PaidGateway:
    """Stripe as it reports a refunded Checkout Session: still "paid"."""

    def __init__(self) -> None:
        self.lookups: list[str] = []

    def checkout_status(self, session_id):
        self.lookups.append(session_id)
        return status_from_session(session(session_id))


def refund_first(store, amount_refunded: int = 900) -> None:
    """A checkout whose payment is refunded before any credit reaches the ledger."""
    store.record_checkout_started("cs_1", EMAIL, PLAN.id, PLAN.words)
    result = post(store, event("charge.refunded", charge(amount_refunded=amount_refunded)))
    assert (result.status, result.reason) == (200, "unknown payment")
    assert store.balance(EMAIL) == 0


def test_a_late_webhook_does_not_credit_a_payment_refunded_first(store) -> None:
    refund_first(store)

    late = post(store, event("checkout.session.completed", session()))
    retried = post(store, event("checkout.session.completed", session()))

    assert (late.status, late.reason) == (200, REFUNDED_BEFORE_CREDIT)
    assert (retried.status, retried.reason) == (200, DUPLICATE)
    assert store.balance(EMAIL) == 0
    assert [(entry.delta, entry.reason) for entry in store.history(EMAIL)] == [
        (-10_000, "Refund: 10,000 unused words removed"),
        (10_000, "Purchase: 10,000 words"),
    ]
    record = store.purchase("cs_1")
    assert (record.status, record.refunded_amount, record.refunded_words) == (
        "credited", 900, 10_000
    )
    assert store.pending_checkouts(EMAIL) == []


def test_reconciliation_does_not_credit_a_payment_refunded_first(store) -> None:
    refund_first(store)
    sessions = [status_from_session(session())]  # Stripe still says "paid"

    dry = reconcile_checkouts(store, sessions, PLANS)
    applied = reconcile_checkouts(store, sessions, PLANS, apply=True)
    again = reconcile_checkouts(store, sessions, PLANS, apply=True)

    assert [(item.action, item.words) for item in dry] == [(REFUNDED_BEFORE_CREDIT, 0)]
    assert [(item.action, item.words) for item in applied] == [(REFUNDED_BEFORE_CREDIT, 0)]
    assert again == []
    assert store.balance(EMAIL) == 0


def test_the_return_link_does_not_credit_a_payment_refunded_first(store) -> None:
    refund_first(store)
    gateway = PaidGateway()

    assert settle_checkouts(store, gateway, PLANS, email=EMAIL, session_id="cs_1") == 0
    assert gateway.lookups == ["cs_1"]
    assert store.balance(EMAIL) == 0
    assert store.pending_checkouts(EMAIL) == []
    assert settle_checkouts(store, gateway, PLANS, email=EMAIL) == 0
    assert gateway.lookups == ["cs_1"]  # settled: not looked up again


def test_a_partial_refund_before_the_credit_credits_the_rest(store) -> None:
    refund_first(store, amount_refunded=300)

    credited = post(store, event("checkout.session.completed", session()))
    assert credited.reason == CREDITED
    assert store.balance(EMAIL) == 10_000 - 3_333
    rest = post(store, event("charge.refunded", charge(amount_refunded=900)))

    assert rest.reason == "refunded"
    assert store.balance(EMAIL) == 0
    assert store.purchase("cs_1").refunded_words == 10_000


def test_repeated_early_refunds_keep_the_largest_amount(store) -> None:
    refund_first(store, amount_refunded=300)
    post(store, event("charge.refunded", charge(amount_refunded=900)))
    post(store, event("charge.refunded", charge(amount_refunded=300)))  # late and smaller

    assert post(store, event("checkout.session.completed", session())).reason == (
        REFUNDED_BEFORE_CREDIT
    )
    assert store.balance(EMAIL) == 0
    assert store.purchase("cs_1").refunded_amount == 900


def test_a_refund_in_the_other_mode_is_ignored(store) -> None:
    credited_purchase(store)

    result = post(store, event("charge.refunded", charge(), livemode=True),
                  expected_livemode=False)

    assert result.reason == "ignored: other mode"
    assert store.balance(EMAIL) == 10_000


def test_zero_amount_sessions_need_no_payment_but_unpaid_never_credits(store) -> None:
    free = session("cs_z", "no_payment_required", amount_total=0, plan_id=FREE.id)
    not_free = session("cs_nz", "no_payment_required", amount_total=900)
    unpaid = session("cs_up", "unpaid", status="open")

    assert post(store, event("checkout.session.completed", free)).reason == CREDITED
    assert post(store, event("checkout.session.completed", not_free)).reason == "processing"
    assert post(store, event("checkout.session.completed", unpaid)).reason == "open"
    assert store.balance(EMAIL) == FREE.words


def test_unknown_events_get_2xx_without_touching_the_database(store) -> None:
    opened = []

    def provider():
        opened.append(1)
        return store

    payload = json.dumps(event("customer.created", {"id": "cus_1"})).encode()
    result = process_webhook(payload, sign_payload(payload, SECRET), SECRET, provider, PLANS)

    assert (result.status, result.reason) == (200, "ignored")
    assert opened == []


def test_forged_and_malformed_requests_are_refused_before_the_database(store) -> None:
    opened = []

    def provider():
        opened.append(1)
        return store

    payload = json.dumps(event("checkout.session.completed", session())).encode()
    forged = process_webhook(payload, sign_payload(payload, "whsec_wrong"), SECRET, provider, PLANS)
    stale_header = sign_payload(payload, SECRET, int(time.time()) - 3600)
    stale = process_webhook(payload, stale_header, SECRET, provider, PLANS)
    not_json = process_webhook(b"not json", sign_payload(b"not json", SECRET), SECRET, provider,
                               PLANS)
    unconfigured = process_webhook(payload, sign_payload(payload, SECRET), "", provider, PLANS)

    assert forged.status == stale.status == not_json.status == 400
    assert unconfigured.status == 500
    assert opened == []
    assert store.balance(EMAIL) == 0


def test_event_without_a_session_object_is_refused(store) -> None:
    result = post(store, {"type": "checkout.session.completed", "data": {}})

    assert result.status == 400


def test_events_from_the_other_stripe_mode_are_ignored(store) -> None:
    result = post(store, event("checkout.session.completed", session(), livemode=False),
                  expected_livemode=True)

    assert (result.status, result.reason) == (200, "ignored: other mode")
    assert store.balance(EMAIL) == 0


def test_database_outage_asks_stripe_to_retry() -> None:
    def provider():
        raise DatabaseUnavailable()

    payload = json.dumps(event("checkout.session.completed", session())).encode()
    result = process_webhook(payload, sign_payload(payload, SECRET), SECRET, provider, PLANS)

    assert result.status == 503


@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
def test_webhook_polling_and_reconciliation_together_credit_once(store_factory) -> None:
    """Nine sessions at once, three by each route; on PostgreSQL this tests the lock keys."""
    store_factory().record_checkout_started("cs_r", EMAIL, PLAN.id, PLAN.words)
    paid = session("cs_r")

    class Gateway:
        def checkout_status(self, session_id):
            return status_from_session(paid, session_id)

    results: list[int] = []
    errors: list[BaseException] = []
    start = threading.Barrier(9)

    def via_webhook(local) -> int:
        outcome = handle_event(event("checkout.session.completed", paid), local, PLANS)
        return 10_000 if outcome.reason == CREDITED else 0

    def via_polling(local) -> int:
        return settle_checkouts(local, Gateway(), PLANS, email=EMAIL)

    def via_reconcile(local) -> int:
        items = reconcile_checkouts(local, [status_from_session(paid)], PLANS, apply=True)
        return sum(item.words for item in items)

    def run(route) -> None:
        try:
            local = store_factory()
            start.wait(timeout=30)  # a thread that died first breaks the barrier, not hangs it
            results.append(route(local))
        except BaseException as exc:  # noqa: BLE001 - a failed thread fails the test
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(route,))
               for route in [via_webhook, via_polling, via_reconcile] * 3]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert len(results) == 9
    assert sorted(results) == [0] * 8 + [10_000]
    assert store_factory().balance(EMAIL) == 10_000
    assert store_factory().purchase("cs_r").status == "credited"


# --- the standalone app ----------------------------------------------------------------


def test_webhook_app_routes(store) -> None:
    testclient = pytest.importorskip("starlette.testclient")
    import webhook_app

    app = webhook_app.create_app(
        store_factory=lambda: store, secret=SECRET, plans=PLANS, expected_livemode=False
    )
    client = testclient.TestClient(app)
    payload = json.dumps(event("checkout.session.completed", session("cs_http"))).encode()

    ok = client.post("/stripe/webhook", content=payload,
                     headers={"Stripe-Signature": sign_payload(payload, SECRET)})
    again = client.post("/stripe/webhook", content=payload,
                        headers={"Stripe-Signature": sign_payload(payload, SECRET)})
    bad = client.post("/stripe/webhook", content=payload, headers={"Stripe-Signature": "t=1,v1=0"})
    too_big = client.post("/stripe/webhook", content=b"x" * (webhook_app.MAX_BODY_BYTES + 1))
    health = client.get("/health")

    assert (ok.status_code, ok.json()) == (200, {"result": CREDITED})
    assert (again.status_code, again.json()) == (200, {"result": DUPLICATE})
    assert bad.status_code == 400
    assert too_big.status_code == 413
    assert health.status_code == 200
    assert health.json() == {
        "status": "ok", "database": "ok", "backend": store.backend, "configured": True
    }
    assert client.get("/stripe/webhook").status_code == 405
    assert store.balance(EMAIL) == 10_000


def test_webhook_health_reports_a_database_outage() -> None:
    testclient = pytest.importorskip("starlette.testclient")
    import webhook_app

    def provider():
        raise DatabaseUnavailable()

    client = testclient.TestClient(webhook_app.create_app(provider, secret="", plans=PLANS))

    assert client.get("/health").json() == {
        "status": "ok", "database": "unavailable", "backend": None, "configured": False
    }


# --- the webhook service in production (ACC-5) -------------------------------------------

WEBHOOK_PRODUCTION = {
    "APP_ENV": "production",
    "DATABASE_URL": "postgresql://user:pw-s3cret@db.example/scholarfix?sslmode=require",
    "STRIPE_WEBHOOK_SECRET": "whsec_s3cretvalue",
    "ANALYTICS_SALT": "a-long-random-salt-s3cret",
}


@pytest.mark.parametrize(
    ("change", "setting"),
    [
        ({"DATABASE_URL": ""}, "DATABASE_URL"),
        ({"DATABASE_URL": "sqlite:///s3cret.db"}, "DATABASE_URL"),
        ({"STRIPE_WEBHOOK_SECRET": ""}, "STRIPE_WEBHOOK_SECRET"),
    ],
)
def test_webhook_settings_that_stop_production(change: dict, setting: str) -> None:
    import config

    problems = config.webhook_problems("production", {**WEBHOOK_PRODUCTION, **change})

    assert [p.setting for p in problems if p.critical] == [setting]
    assert "s3cret" not in " ".join(str(p) for p in problems)
    assert config.webhook_problems("production", WEBHOOK_PRODUCTION) == []


def test_webhook_settings_in_development_only_warn() -> None:
    import config

    problems = config.webhook_problems("development", {})

    assert [(p.setting, p.critical) for p in problems] == [("STRIPE_WEBHOOK_SECRET", False)]


def test_the_app_and_the_webhook_share_the_database_check() -> None:
    import config

    app_problem = next(
        p for p in config.validate("production", {**WEBHOOK_PRODUCTION, "DATABASE_URL": ""})
        if p.setting == "DATABASE_URL"
    )
    webhook_problem = next(
        p for p in config.webhook_problems("production", {**WEBHOOK_PRODUCTION,
                                                          "DATABASE_URL": ""})
        if p.setting == "DATABASE_URL"
    )
    assert app_problem == webhook_problem


@pytest.mark.parametrize("missing", ["DATABASE_URL", "STRIPE_WEBHOOK_SECRET"])
def test_webhook_service_refuses_to_start_in_production(monkeypatch, missing: str) -> None:
    pytest.importorskip("starlette")
    import config
    import webhook_app

    for name, value in {**WEBHOOK_PRODUCTION, missing: ""}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(config, "APP_ENV", "production")

    with pytest.raises(SystemExit) as stopped:
        webhook_app._startup()

    assert missing in str(stopped.value) and "s3cret" not in str(stopped.value)


def test_webhook_service_never_uses_sqlite_in_production(monkeypatch, tmp_path: Path) -> None:
    """Even an app built without the start-up check answers 503 rather than use a file."""
    testclient = pytest.importorskip("starlette.testclient")
    import config
    import webhook_app

    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "must-not-exist.db")
    client = testclient.TestClient(
        webhook_app.create_app(secret=SECRET, plans=PLANS, expected_livemode=False)
    )
    payload = json.dumps(event("checkout.session.completed", session())).encode()

    result = client.post("/stripe/webhook", content=payload,
                         headers={"Stripe-Signature": sign_payload(payload, SECRET)})
    health = client.get("/health")

    assert result.status_code == 503
    assert health.json()["database"] == "unavailable" and health.json()["backend"] is None
    assert not (tmp_path / "must-not-exist.db").exists()


# --- reconciliation --------------------------------------------------------------------


def test_reconcile_dry_run_reports_and_changes_nothing(store) -> None:
    store.record_checkout_started("cs_paid", EMAIL, PLAN.id, PLAN.words)
    store.record_checkout_started("cs_lapsed", EMAIL, PLAN.id, PLAN.words)
    store.credit_purchase("cs_done", EMAIL, PLAN.id, PLAN.words, "Purchase")
    sessions = [
        status_from_session(session("cs_paid")),
        status_from_session(session("cs_lapsed", "unpaid", "expired")),
        status_from_session(session("cs_done")),
        status_from_session(session("cs_foreign", plan_id=None)),
        status_from_session(session("cs_waiting", "unpaid", "open")),
    ]

    items = reconcile_checkouts(store, sessions, PLANS)

    assert [(item.session_id, item.action, item.words) for item in items] == [
        ("cs_paid", "credit", 10_000),
        ("cs_lapsed", "mark expired", 0),
    ]
    assert store.balance(EMAIL) == 10_000  # only the earlier credit
    assert store.purchase("cs_paid").status == "open"
    assert store.purchase("cs_lapsed").status == "open"


def test_reconcile_apply_credits_and_is_safe_to_repeat(store) -> None:
    store.record_checkout_started("cs_paid", EMAIL, PLAN.id, PLAN.words)
    store.record_checkout_started("cs_lapsed", EMAIL, PLAN.id, PLAN.words)
    sessions = [
        status_from_session(session("cs_paid")),
        status_from_session(session("cs_lapsed", "unpaid", "expired")),
    ]

    first = reconcile_checkouts(store, sessions, PLANS, apply=True)
    second = reconcile_checkouts(store, sessions, PLANS, apply=True)

    assert [(item.action, item.words) for item in first] == [
        (CREDITED, 10_000), ("marked expired", 0)
    ]
    assert second == []
    assert store.balance(EMAIL) == 10_000
    assert store.purchase("cs_lapsed").status == "expired"


def test_reconcile_brings_records_of_older_credits_up_to_date(store) -> None:
    # A credit made by the release before purchase records existed.
    store.add_words(EMAIL, PLAN.words, "Purchase: 10,000 words", ref="stripe:cs_legacy")
    sessions = [status_from_session(session("cs_legacy"))]

    assert [item.action for item in reconcile_checkouts(store, sessions, PLANS)] == ["record"]
    assert [item.action for item in reconcile_checkouts(store, sessions, PLANS, apply=True)] == [
        DUPLICATE
    ]
    assert store.purchase("cs_legacy").status == "credited"
    assert store.balance(EMAIL) == 10_000


def test_reconcile_script_runs_against_a_fake_gateway(store) -> None:
    from scripts.reconcile_payments import run

    class Gateway:
        mode = "test"

        def recent_checkouts(self, since):
            assert since < time.time()
            return [status_from_session(session("cs_s"))]

    lines: list[str] = []
    assert run(store, Gateway(), PLANS, days=7, apply=False, out=lines.append) == 0
    assert store.balance(EMAIL) == 0
    assert "cs_s" in "\n".join(lines) and EMAIL not in "\n".join(lines)
    assert run(store, Gateway(), PLANS, days=7, apply=True, out=lines.append) == 0
    assert store.balance(EMAIL) == 10_000


def test_reconcile_script_refuses_sqlite_in_production(monkeypatch, tmp_path: Path) -> None:
    import config
    from scripts.reconcile_payments import main

    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_live_not_used")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "must-not-exist.db")
    lines: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *args, **_kwargs: lines.append(" ".join(args)))

    assert main(["--apply"]) == 2
    assert "DATABASE_URL" in "\n".join(lines)
    assert not (tmp_path / "must-not-exist.db").exists()


# --- gateway ---------------------------------------------------------------------------


def test_checkout_states() -> None:
    assert checkout_state("paid", "complete", 900) == PAID
    assert checkout_state("no_payment_required", "complete", 0) == PAID
    assert checkout_state("no_payment_required", "open", 0) == "open"
    assert checkout_state("unpaid", "complete", 900) == PROCESSING
    assert checkout_state("unpaid", "expired", 900) == "expired"
    assert checkout_state("unpaid", "open", 900) == "open"


def test_status_reads_the_buyer_from_client_reference_id_only() -> None:
    status = status_from_session(session(email=None))

    assert status.email == ""
    assert (status.amount_total, status.currency, status.payment_status) == (900, "gbp", "paid")


def test_gateway_lists_recent_checkouts_page_by_page() -> None:
    calls = []

    class Page:
        def auto_paging_iter(self):
            yield session("cs_1")
            yield SimpleNamespace(**{**session("cs_2", "unpaid", "expired"), "metadata": None})

    class Session:
        @staticmethod
        def list(**kwargs):
            calls.append(kwargs)
            return Page()

    client = SimpleNamespace(checkout=SimpleNamespace(Session=Session))
    statuses = list(StripeGateway("sk_test_x", client=client).recent_checkouts(1_765_000_000))

    assert [(s.session_id, s.state, s.plan_id) for s in statuses] == [
        ("cs_1", PAID, PLAN.id),
        ("cs_2", "expired", ""),
    ]
    assert calls == [{"api_key": "sk_test_x", "created": {"gte": 1_765_000_000}, "limit": 100}]


def test_gateway_list_errors_become_billing_errors() -> None:
    class Session:
        @staticmethod
        def list(**kwargs):
            raise RuntimeError("network down")

    client = SimpleNamespace(checkout=SimpleNamespace(Session=Session))
    with pytest.raises(BillingError):
        list(StripeGateway("sk_test_x", client=client).recent_checkouts(0))


def test_keys_from_the_wrong_mode_are_refused() -> None:
    assert stripe_key_problem("sk_test_abc", "development") is None
    assert stripe_key_problem("sk_live_abc", "production") is None
    assert stripe_key_problem("rk_live_abc", "production") is None
    assert "live key" in stripe_key_problem("sk_live_abc", "development")
    assert "test key" in stripe_key_problem("sk_test_abc", "production")
    assert "does not look like" in stripe_key_problem("pk_live_abc", "production")
    with pytest.raises(BillingError, match="live key") as raised:
        StripeGateway("sk_live_s3cret", client=object(), app_env="development")
    assert "s3cret" not in str(raised.value)
    assert StripeGateway("sk_test_x", client=object(), app_env="development").mode == "test"


def test_apply_checkout_refuses_paid_sessions_of_deleted_accounts(store) -> None:
    store.record_checkout_started("cs_d", EMAIL, PLAN.id, PLAN.words)
    store.delete_account(EMAIL, "abc123")

    outcome = apply_checkout(store, PLANS, status_from_session(session("cs_d")))

    assert outcome.outcome == "deleted_account"
    assert store.query("SELECT COUNT(*) FROM ledger") == [(0,)]


def test_a_deleted_accounts_credited_purchase_is_done_for_reconciliation(store, caplog) -> None:
    """ACC-8: deletion removes the ledger, but the purchase stays credited and delivered."""
    from scripts.reconcile_payments import run

    store.record_checkout_started("cs_d", EMAIL, PLAN.id, PLAN.words)
    assert post(store, event("checkout.session.completed", session("cs_d"))).reason == CREDITED
    store.delete_account(EMAIL, "abc123")
    sessions = [status_from_session(session("cs_d"))]

    class Gateway:
        mode = "test"

        def recent_checkouts(self, since):
            return sessions

    caplog.set_level("INFO")
    assert reconcile_checkouts(store, sessions, PLANS) == []
    assert reconcile_checkouts(store, sessions, PLANS, apply=True) == []
    lines: list[str] = []
    assert run(store, Gateway(), PLANS, days=7, apply=True, out=lines.append) == 0
    assert "Nothing to do" in "\n".join(lines)
    late = post(store, event("checkout.session.completed", session("cs_d")))

    assert (late.status, late.reason) == (200, DUPLICATE)
    assert "refund" not in caplog.text.lower()
    assert store.purchase("cs_d").status == "credited"
    assert store.query("SELECT COUNT(*) FROM ledger") == [(0,)]


def test_an_uncredited_purchase_of_a_deleted_account_still_needs_attention(store, caplog) -> None:
    store.record_checkout_started("cs_u", EMAIL, PLAN.id, PLAN.words)
    store.delete_account(EMAIL, "abc123")
    sessions = [status_from_session(session("cs_u"))]

    dry = reconcile_checkouts(store, sessions, PLANS)
    applied = reconcile_checkouts(store, sessions, PLANS, apply=True)

    assert [(item.action, item.words) for item in dry] == [("deleted_account", 0)]
    assert [(item.action, item.words) for item in applied] == [("deleted_account", 0)]
    assert "never credited" in caplog.text and "refund" in caplog.text.lower()
    assert store.query("SELECT COUNT(*) FROM ledger") == [(0,)]
