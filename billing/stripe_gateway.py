"""Thin wrapper around the Stripe API calls the app makes.

Only Stripe Checkout is used: the customer pays on Stripe's page, so card
details never reach this app. Keeping the calls here lets the settlement
logic be tested with a stand-in gateway.
"""

from __future__ import annotations

from dataclasses import dataclass

from billing.plans import Plan

PAID = "paid"
OPEN = "open"
EXPIRED = "expired"

_ZERO_DECIMAL_CURRENCIES = {"jpy", "krw", "vnd", "clp", "isk", "ugx", "xaf", "xof"}


class BillingError(RuntimeError):
    """Raised when Stripe cannot be reached or rejects a request."""


@dataclass(frozen=True)
class CheckoutLink:
    """A checkout the customer can be sent to."""

    session_id: str
    url: str


@dataclass(frozen=True)
class CheckoutStatus:
    """Where a checkout stands."""

    session_id: str
    state: str
    email: str = ""
    plan_id: str = ""


def _get(obj, key: str, default=None):
    """Read a field from a Stripe object or a plain dictionary."""
    if obj is None:
        return default
    try:
        value = obj[key]
    except (KeyError, TypeError, IndexError):
        value = getattr(obj, key, default)
    return default if value is None else value


class StripeGateway:
    """Calls Stripe with the given secret key. ``client`` replaces the stripe module in tests."""

    def __init__(self, secret_key: str, client=None) -> None:
        if client is None:
            try:
                import stripe as client
            except ImportError as exc:  # pragma: no cover - depends on the environment
                raise BillingError("The stripe package is not installed.") from exc
        self._stripe = client
        self._key = secret_key

    def create_checkout(
        self, plan: Plan, email: str, success_url: str, cancel_url: str
    ) -> CheckoutLink:
        """Create a Checkout page for one word pack."""
        arguments = {
            "mode": "payment",
            "line_items": [{"price": plan.stripe_price_id, "quantity": 1}],
            "client_reference_id": email,
            "metadata": {"plan_id": plan.id},
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        if "@" in email and "." in email.rsplit("@", 1)[-1]:
            arguments["customer_email"] = email
        try:
            session = self._stripe.checkout.Session.create(api_key=self._key, **arguments)
        except Exception as exc:
            raise BillingError(str(exc)) from exc
        return CheckoutLink(session_id=_get(session, "id", ""), url=_get(session, "url", ""))

    def checkout_status(self, session_id: str) -> CheckoutStatus:
        """Report whether a checkout has been paid, is still open, or has lapsed."""
        try:
            session = self._stripe.checkout.Session.retrieve(session_id, api_key=self._key)
        except Exception as exc:
            raise BillingError(str(exc)) from exc
        if _get(session, "payment_status") == "paid":
            state = PAID
        elif _get(session, "status") == "open":
            state = OPEN
        else:
            state = EXPIRED
        return CheckoutStatus(
            session_id=session_id,
            state=state,
            email=_get(session, "client_reference_id", ""),
            plan_id=_get(_get(session, "metadata"), "plan_id", ""),
        )

    def price_label(self, price_id: str) -> str:
        """The price as Stripe holds it, for example ``"9.00 GBP"``."""
        try:
            price = self._stripe.Price.retrieve(price_id, api_key=self._key)
        except Exception as exc:
            raise BillingError(str(exc)) from exc
        currency = str(_get(price, "currency", "")).lower()
        amount = int(_get(price, "unit_amount", 0))
        if currency in _ZERO_DECIMAL_CURRENCIES:
            return f"{amount:,} {currency.upper()}"
        return f"{amount / 100:,.2f} {currency.upper()}"
