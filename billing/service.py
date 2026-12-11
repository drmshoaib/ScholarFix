"""Start purchases and settle them into the word ledger."""

from __future__ import annotations

from accounts.store import AccountStore
from billing.plans import Plan
from billing.stripe_gateway import EXPIRED, PAID, BillingError


def start_checkout(store: AccountStore, gateway, plan: Plan, email: str, base_url: str) -> str:
    """Create a checkout for ``plan`` and return the URL to send the customer to."""
    base = base_url.rstrip("/")
    link = gateway.create_checkout(
        plan,
        email,
        success_url=f"{base}/?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{base}/?checkout=cancelled",
    )
    store.add_pending_checkout(link.session_id, email, plan.id)
    return link.url


def settle_checkouts(
    store: AccountStore,
    gateway,
    plans: dict[str, Plan],
    email: str | None = None,
    session_id: str | None = None,
) -> int:
    """Credit any paid checkouts and return the number of words added.

    Looks at the account's pending checkouts and, if given, one session id from
    a return URL. Each payment is credited once, to the account that started
    it, however often this runs. A checkout that cannot be read is left pending.
    """
    session_ids = list(store.pending_checkouts(email)) if email else []
    if session_id and session_id not in session_ids:
        session_ids.append(session_id)

    credited = 0
    for current in session_ids:
        try:
            status = gateway.checkout_status(current)
        except BillingError:
            continue
        if status.state == PAID:
            plan = plans.get(status.plan_id)
            if plan and status.email:
                added = store.add_words(
                    status.email, plan.words, f"Purchase: {plan.label}", ref=f"stripe:{current}"
                )
                credited += plan.words if added else 0
                store.remove_pending_checkout(current)
        elif status.state == EXPIRED:
            store.remove_pending_checkout(current)
    return credited
