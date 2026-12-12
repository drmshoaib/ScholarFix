"""Start purchases and settle them into the word ledger.

``apply_checkout`` is the one place a Checkout Session is turned into words. Three paths
call it with a session read on the server, never with what a redirect URL claims:

- ``settle_checkouts``, when the customer returns from Stripe or presses Refresh;
- the signed webhook (``billing.webhook``);
- ``reconcile_checkouts``, run by ``scripts/reconcile_payments.py``.

Crediting is idempotent: the ledger credit carries the reference ``stripe:<session id>``,
which is UNIQUE, and is written in the same transaction that marks the purchase credited.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass

import analytics
from accounts.identity import DELETED_PREFIX, normalise_email
from accounts.store import AccountStore
from billing.plans import Plan
from billing.stripe_gateway import (
    EXPIRED,
    PAID,
    PROCESSING,
    BillingError,
    CheckoutStatus,
    object_id,
)

LOGGER = logging.getLogger(__name__)

# Outcomes of apply_checkout.
CREDITED = "credited"
DUPLICATE = "duplicate"
STILL_OPEN = "open"
WAITING = "processing"
FAILED = "failed"
LAPSED = "expired"
UNKNOWN_PLAN = "unknown_plan"
MISSING_EMAIL = "missing_email"
DELETED_ACCOUNT = "deleted_account"
NOT_OURS = "not_ours"
# Paid, but refunded before any credit reached the ledger: the credit and the refund were
# applied together, so no words were added (ACC-4).
REFUNDED_BEFORE_CREDIT = "refunded before credit"
# Outcomes that need someone to look at the payment.
NEEDS_ATTENTION = frozenset({UNKNOWN_PLAN, MISSING_EMAIL, DELETED_ACCOUNT})

# A Checkout Session id in the form Stripe issues. Anything else from a return link is
# ignored before it can reach Stripe or the log (SEC-15).
_SESSION_ID_RE = re.compile(r"cs_(?:test|live)_[A-Za-z0-9]{10,200}")


def valid_session_id(value: object) -> bool:
    """Whether ``value`` has the form of a Stripe Checkout Session id."""
    return isinstance(value, str) and _SESSION_ID_RE.fullmatch(value) is not None


@dataclass(frozen=True)
class Settlement:
    """What happened to one Checkout Session."""

    session_id: str
    outcome: str
    words_added: int = 0


def start_checkout(store: AccountStore, gateway, plan: Plan, email: str, base_url: str) -> str:
    """Create a checkout for ``plan`` and return the URL to send the customer to."""
    base = base_url.rstrip("/")
    link = gateway.create_checkout(
        plan,
        email,
        success_url=f"{base}/?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{base}/?checkout=cancelled",
    )
    store.record_checkout_started(link.session_id, email, plan.id, plan.words)
    analytics.track("checkout_started", email, plan_id=plan.id, words=plan.words)
    return link.url


def apply_checkout(
    store: AccountStore,
    plans: dict[str, Plan],
    status: CheckoutStatus,
    *,
    failed: bool = False,
    source: str = "polling",
) -> Settlement:
    """Record a Checkout Session's state and credit it once if it has been paid.

    The words and account come from the purchase recorded when the checkout started, or
    else from the plan named in the session's metadata and its ``client_reference_id``.
    ``failed`` marks an asynchronous payment that did not clear. Raises
    ``DatabaseUnavailable`` if the database cannot be reached, so a webhook can be retried.
    """
    session_id = status.session_id
    record = store.purchase(session_id)
    if record is None and not status.plan_id:
        return Settlement(session_id, NOT_OURS)

    plan = plans.get(record.plan_id if record else status.plan_id)
    email = record.email if record else normalise_email(status.email or "")
    plan_id = record.plan_id if record else status.plan_id
    words = record.words if record else (plan.words if plan else 0)
    details = {
        "email": email or None,
        "plan_id": plan_id,
        "words": words or None,
        "amount_total": status.amount_total,
        "currency": status.currency or None,
    }

    if failed:
        store.set_purchase_status(session_id, "failed", **details)
        return Settlement(session_id, FAILED)

    if status.state == PAID:
        if not email:
            LOGGER.error("Paid checkout %s has no account email; not credited", session_id)
            return Settlement(session_id, MISSING_EMAIL)
        if email.startswith(DELETED_PREFIX):
            if record is not None and record.status == "credited":
                # Delivered before the account was deleted; deletion removed the ledger.
                return Settlement(session_id, DUPLICATE)
            LOGGER.error(
                "Paid checkout %s belongs to a deleted account and was never credited; "
                "refund it",
                session_id,
            )
            return Settlement(session_id, DELETED_ACCOUNT)
        if words <= 0:
            LOGGER.error("Paid checkout %s names an unknown plan; not credited", session_id)
            return Settlement(session_id, UNKNOWN_PLAN)
        label = plan.label if plan else f"{words:,} words"
        added = store.credit_purchase(
            session_id,
            email,
            plan_id,
            words,
            f"Purchase: {label}",
            amount_total=status.amount_total,
            currency=status.currency or None,
            payment_intent=status.payment_intent or None,
        )
        if not added:
            return Settlement(session_id, DUPLICATE)
        # A refund that arrived first has been applied with the credit; count what is left.
        credited = store.purchase(session_id)
        kept = max(words - int((credited.refunded_words if credited else 0) or 0), 0)
        if not kept:
            LOGGER.warning(
                "Paid checkout %s was refunded before it was credited; no words added",
                session_id,
            )
            return Settlement(session_id, REFUNDED_BEFORE_CREDIT)
        analytics.track(
            "purchase_confirmed",
            email,
            plan_id=plan_id,
            words=words,
            amount_total=status.amount_total,
            currency=status.currency,
            source=source,
        )
        return Settlement(session_id, CREDITED, kept)

    if status.state == EXPIRED:
        store.set_purchase_status(session_id, "expired", **details)
        return Settlement(session_id, LAPSED)
    if status.state == PROCESSING:
        store.set_purchase_status(session_id, "processing", **details)
        return Settlement(session_id, WAITING)
    return Settlement(session_id, STILL_OPEN)


@dataclass(frozen=True)
class RefundOutcome:
    """What happened to one refunded charge."""

    outcome: str  # "refunded", "duplicate" or "unknown payment"
    words_removed: int = 0


REFUNDED = "refunded"
UNKNOWN_PAYMENT = "unknown payment"


def apply_refund(store: AccountStore, charge) -> RefundOutcome:
    """Record a refunded charge against its purchase and remove the unspent words it bought.

    ``charge`` is the Charge object of a ``charge.refunded`` event. Its ``amount_refunded``
    is the total refunded so far, so a repeated or late event removes nothing more. Raises
    ``DatabaseUnavailable`` if the database cannot be reached, so the webhook is retried.
    """
    payment_intent = object_id(_field(charge, "payment_intent"))
    charge_id = str(_field(charge, "id") or "")
    try:
        amount = int(_field(charge, "amount") or 0)
        amount_refunded = int(_field(charge, "amount_refunded") or 0)
    except (TypeError, ValueError):
        amount, amount_refunded = 0, 0
    if not payment_intent or not charge_id or amount_refunded <= 0:
        return RefundOutcome(UNKNOWN_PAYMENT)
    record = store.record_refund(
        payment_intent, charge_id, amount, amount_refunded, _field(charge, "refunded") is True
    )
    if record is None:
        # Kept by the store: if this payment is credited later, the refund is applied with
        # the credit (ACC-4). A refund of another product's payment is kept and never used.
        LOGGER.warning(
            "Refund of charge %s matches no credited purchase yet; it is kept, and a later "
            "credit of the payment will be cancelled by it",
            charge_id,
        )
        return RefundOutcome(UNKNOWN_PAYMENT)
    if not record.new:
        return RefundOutcome(DUPLICATE)
    LOGGER.info(
        "Refund recorded for checkout %s: %d words removed", record.session_id,
        record.words_removed,
    )
    return RefundOutcome(REFUNDED, record.words_removed)


def _field(obj, key: str):
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def settle_checkouts(
    store: AccountStore,
    gateway,
    plans: dict[str, Plan],
    email: str | None = None,
    session_id: str | None = None,
    source: str = "polling",
) -> int:
    """Credit any paid checkouts and return the number of words added.

    Looks at the account's pending checkouts. Each session is read from Stripe on the
    server, and each payment is credited once, to the account that started it, however
    often this runs. A checkout that cannot be read is left pending.

    ``session_id`` comes from a return URL and is only a hint: it is read first if it has
    Stripe's form and is one of this account's pending checkouts, and is otherwise ignored,
    so a made-up or another account's id is never sent to Stripe (SEC-15).
    """
    session_ids = list(store.pending_checkouts(email)) if email else []
    if session_id and valid_session_id(session_id) and session_id in session_ids:
        session_ids.remove(session_id)
        session_ids.insert(0, session_id)

    credited = 0
    for current in session_ids:
        try:
            status = gateway.checkout_status(current)
        except BillingError:
            continue
        credited += apply_checkout(store, plans, status, source=source).words_added
    return credited


@dataclass(frozen=True)
class ReconcileItem:
    """One Checkout Session seen by reconciliation."""

    session_id: str
    state: str
    plan_id: str
    action: str  # "credit", "record", "mark expired", or the outcome when applied
    words: int = 0


def reconcile_checkouts(
    store: AccountStore,
    sessions: Iterable[CheckoutStatus],
    plans: dict[str, Plan],
    apply: bool = False,
) -> list[ReconcileItem]:
    """Find paid sessions that hold no credit, and expired ones still marked open.

    With ``apply=False`` (the default) nothing is written. Sessions without a ``plan_id``
    in their metadata were not created by this app and are skipped. A purchase marked
    credited is done whatever the ledger holds: deleting an account removes its ledger
    but leaves the purchase, which was delivered (ACC-8).
    """
    items = []
    for status in sessions:
        session_id, state, plan_id = status.session_id, status.state, status.plan_id
        record = store.purchase(session_id)
        if record is None and not plan_id:
            continue
        if state == PAID:
            if record is not None and record.status == "credited":
                continue
            credited = store.is_credited(session_id)
            email = record.email if record else normalise_email(status.email or "")
            if apply:
                outcome = apply_checkout(store, plans, status, source="reconcile")
                action, words = outcome.outcome, outcome.words_added
            elif credited:
                # Credited by older code: only the purchase record needs bringing up to date.
                action, words = "record", 0
            elif email.startswith(DELETED_PREFIX):
                action, words = DELETED_ACCOUNT, 0
            elif store.refunded_before_credit(status.payment_intent):
                # Stripe still reports a refunded session as paid; applying it adds nothing.
                action, words = REFUNDED_BEFORE_CREDIT, 0
            else:
                plan = plans.get(record.plan_id if record else plan_id)
                action = "credit"
                words = record.words if record else (plan.words if plan else 0)
            items.append(ReconcileItem(session_id, state, plan_id, action, words))
        elif state in (EXPIRED, PROCESSING) and record is not None and record.status == "open":
            if apply:
                apply_checkout(store, plans, status, source="reconcile")
            action = f"marked {state}" if apply else f"mark {state}"
            items.append(ReconcileItem(session_id, state, plan_id, action))
    return items
