"""Thin wrapper around the Stripe API calls the app makes.

Only Stripe Checkout is used: the customer pays on Stripe's page, so card
details never reach this app. Keeping the calls here lets the settlement
logic be tested with a stand-in gateway.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from billing.plans import Plan

PAID = "paid"
OPEN = "open"
EXPIRED = "expired"
# Completed on Stripe's page, but the payment has not cleared yet (for example a bank debit).
PROCESSING = "processing"

# Currencies whose Stripe amounts are in whole units rather than hundredths.
_ZERO_DECIMAL_CURRENCIES = {
    "bif", "clp", "djf", "gnf", "isk", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd",
    "vuv", "xaf", "xof", "xpf",
}


def format_amount(amount: int, currency: str) -> str:
    """A Stripe amount in the currency's smallest unit, as ``"9.00 GBP"`` or ``"1,200 JPY"``."""
    currency = str(currency or "").lower()
    if currency in _ZERO_DECIMAL_CURRENCIES:
        return f"{amount:,} {currency.upper()}"
    return f"{amount / 100:,.2f} {currency.upper()}"


class BillingError(RuntimeError):
    """Raised when Stripe cannot be reached or rejects a request."""


@dataclass(frozen=True)
class CheckoutLink:
    """A checkout the customer can be sent to."""

    session_id: str
    url: str


@dataclass(frozen=True)
class CheckoutStatus:
    """Where a checkout stands, as read from Stripe on the server.

    Two statuses are equal when they agree on the session, state, account and plan; the raw
    Stripe fields after those are kept for records and do not take part in comparisons.
    """

    session_id: str
    state: str
    email: str = ""
    plan_id: str = ""
    payment_status: str = field(default="", compare=False)
    status: str = field(default="", compare=False)
    amount_total: int | None = field(default=None, compare=False)
    currency: str = field(default="", compare=False)
    payment_intent: str = field(default="", compare=False)


def _get(obj, key: str, default=None):
    """Read a field from a Stripe object or a plain dictionary."""
    if obj is None:
        return default
    try:
        value = obj[key]
    except (KeyError, TypeError, IndexError):
        value = getattr(obj, key, default)
    return default if value is None else value


def checkout_state(payment_status: str, status: str, amount_total: int | None) -> str:
    """Classify a Checkout Session.

    Only ``payment_status == "paid"`` counts as paid, plus ``"no_payment_required"`` on a
    completed session whose total is zero. ``"unpaid"`` is never paid: a completed but unpaid
    session is waiting for a delayed payment method to clear.
    """
    if payment_status == "paid":
        return PAID
    if payment_status == "no_payment_required" and status == "complete" and amount_total == 0:
        return PAID
    if status == "expired":
        return EXPIRED
    if status == "complete":
        return PROCESSING
    return OPEN


def status_from_session(session, session_id: str | None = None) -> CheckoutStatus:
    """Build a ``CheckoutStatus`` from a Checkout Session object or dictionary.

    The account is the ``client_reference_id`` the app set when it created the session, never
    an address the customer typed on Stripe's page.
    """
    payment_status = str(_get(session, "payment_status", ""))
    status = str(_get(session, "status", ""))
    raw_amount = _get(session, "amount_total")
    try:
        amount_total = int(raw_amount) if raw_amount is not None else None
    except (TypeError, ValueError):
        amount_total = None
    return CheckoutStatus(
        session_id=session_id or str(_get(session, "id", "")),
        state=checkout_state(payment_status, status, amount_total),
        email=str(_get(session, "client_reference_id", "")),
        plan_id=str(_get(_get(session, "metadata"), "plan_id", "")),
        payment_status=payment_status,
        status=status,
        amount_total=amount_total,
        currency=str(_get(session, "currency", "")).lower(),
        payment_intent=object_id(_get(session, "payment_intent")),
    )


def object_id(value) -> str:
    """The id of a Stripe reference, which is either an id string or an expanded object."""
    if value is None or isinstance(value, str):
        return value or ""
    return str(_get(value, "id", ""))


def stripe_key_mode(key: str) -> str:
    """``live``, ``test`` or ``unknown`` for a Stripe secret or restricted key."""
    key = (key or "").strip()
    if key.startswith(("sk_live_", "rk_live_")):
        return "live"
    if key.startswith(("sk_test_", "rk_test_")):
        return "test"
    return "unknown"


def stripe_key_problem(key: str, app_env: str) -> str | None:
    """Why the key must not be used in this environment, or ``None`` if it may.

    A live key is refused outside production and a test key in production, so a test
    deployment cannot take real money and a live one cannot run on test data.
    """
    if not key:
        return None
    mode = stripe_key_mode(key)
    production = app_env == "production"
    if mode == "unknown":
        return "STRIPE_SECRET_KEY does not look like a Stripe secret key (sk_test_ or sk_live_)."
    if mode == "live" and not production:
        return (
            "STRIPE_SECRET_KEY is a live key (sk_live_) but APP_ENV is not production. "
            "Use a test key (sk_test_) outside production."
        )
    if mode == "test" and production:
        return (
            "STRIPE_SECRET_KEY is a test key (sk_test_) but APP_ENV is production. "
            "Use the live key (sk_live_) in production."
        )
    return None


class StripeGateway:
    """Calls Stripe with the given secret key. ``client`` replaces the stripe module in tests.

    With ``app_env``, a key from the wrong mode is refused with ``BillingError``.
    """

    def __init__(self, secret_key: str, client=None, app_env: str | None = None) -> None:
        if app_env is not None:
            problem = stripe_key_problem(secret_key, app_env)
            if problem:
                raise BillingError(problem)
        if client is None:
            try:
                import stripe as client
            except ImportError as exc:  # pragma: no cover - depends on the environment
                raise BillingError("The stripe package is not installed.") from exc
        self._stripe = client
        self._key = secret_key

    @property
    def mode(self) -> str:
        """``live``, ``test`` or ``unknown``, from the key."""
        return stripe_key_mode(self._key)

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
        return status_from_session(session, session_id=session_id)

    def recent_checkouts(
        self, created_since: int, page_size: int = 100
    ) -> Iterator[CheckoutStatus]:
        """Every Checkout Session created at or after the Unix time ``created_since``."""
        try:
            page = self._stripe.checkout.Session.list(
                api_key=self._key, created={"gte": int(created_since)}, limit=page_size
            )
            for session in page.auto_paging_iter():
                yield status_from_session(session)
        except Exception as exc:
            raise BillingError(str(exc)) from exc

    def price_label(self, price_id: str) -> str:
        """The price as Stripe holds it, for example ``"9.00 GBP"``."""
        try:
            price = self._stripe.Price.retrieve(price_id, api_key=self._key)
        except Exception as exc:
            raise BillingError(str(exc)) from exc
        return format_amount(int(_get(price, "unit_amount", 0)), _get(price, "currency", ""))
