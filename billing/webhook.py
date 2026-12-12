"""Stripe webhook: signature verification and Checkout event handling.

The signature check follows Stripe's documented scheme with the standard library only, so
it needs no Stripe SDK and can be tested offline. The ``Stripe-Signature`` header holds a
timestamp ``t=`` and one or more ``v1=`` signatures. Each is the hex HMAC-SHA256, keyed with
the endpoint's signing secret (``whsec_...``), of ``"{t}.{raw body}"``. A request passes if
any ``v1`` value matches (compared in constant time) and ``t`` is within the tolerance.

Checkout events are handled through ``billing.service.apply_checkout``, the same idempotent
path the app and the reconciliation script use, so a repeated or late event credits nothing
twice. ``charge.refunded`` goes to ``billing.service.apply_refund``, which records the refund
against the purchase and removes the words it covers that are still unspent.
Status codes: 2xx for handled, duplicate and ignored events; 400 for a bad signature or
body; 500 when the endpoint is not configured; 503 when the database is unreachable, which
makes Stripe retry later.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from accounts.store import AccountStore, DatabaseUnavailable
from billing.plans import Plan
from billing.service import apply_checkout, apply_refund
from billing.stripe_gateway import status_from_session

LOGGER = logging.getLogger(__name__)

TOLERANCE_SECONDS = 300
COMPLETED = "checkout.session.completed"
ASYNC_SUCCEEDED = "checkout.session.async_payment_succeeded"
ASYNC_FAILED = "checkout.session.async_payment_failed"
EXPIRED_EVENT = "checkout.session.expired"
REFUNDED_EVENT = "charge.refunded"
HANDLED_EVENTS = (COMPLETED, ASYNC_SUCCEEDED, ASYNC_FAILED, EXPIRED_EVENT, REFUNDED_EVENT)


class SignatureError(ValueError):
    """The request is not a genuine, recent Stripe webhook."""


@dataclass(frozen=True)
class WebhookResult:
    """The HTTP status to return and a short reason, which never holds customer data."""

    status: int
    reason: str


def compute_signature(payload: bytes, secret: str, timestamp: int) -> str:
    """Hex HMAC-SHA256 of ``"{timestamp}.{payload}"`` keyed with the signing secret."""
    signed = f"{int(timestamp)}.".encode() + payload
    return hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()


def sign_payload(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """A ``Stripe-Signature`` header for ``payload``; for tests and local trials."""
    timestamp = int(time.time()) if timestamp is None else int(timestamp)
    return f"t={timestamp},v1={compute_signature(payload, secret, timestamp)}"


def verify_signature(
    payload: bytes,
    header: str | None,
    secret: str,
    tolerance: int = TOLERANCE_SECONDS,
    now: float | None = None,
) -> int:
    """Check a webhook's signature and age; returns its timestamp or raises ``SignatureError``."""
    if not secret:
        raise SignatureError("No webhook signing secret is configured.")
    if not header:
        raise SignatureError("The Stripe-Signature header is missing.")

    timestamp = None
    signatures = []
    for item in header.split(","):
        key, _, value = item.strip().partition("=")
        if key == "t":
            try:
                timestamp = int(value)
            except ValueError as exc:
                raise SignatureError("The signature timestamp is not a number.") from exc
        elif key == "v1" and value:
            signatures.append(value)
    if timestamp is None or not signatures:
        raise SignatureError("The Stripe-Signature header lacks a timestamp or a v1 signature.")

    expected = compute_signature(payload, secret, timestamp)
    # Compare with every v1 value, without stopping early, in constant time.
    matched = False
    for signature in signatures:
        matched |= hmac.compare_digest(expected, signature)
    if not matched:
        raise SignatureError("No signature matches the payload.")

    current = time.time() if now is None else now
    if abs(current - timestamp) > tolerance:
        raise SignatureError("The signature timestamp is outside the tolerance.")
    return timestamp


def handle_event(
    event: Mapping[str, Any],
    store: AccountStore,
    plans: dict[str, Plan],
    expected_livemode: bool | None = None,
) -> WebhookResult:
    """Apply one verified event. Raises ``DatabaseUnavailable`` if the database is down."""
    event_type = event.get("type")
    if event_type not in HANDLED_EVENTS:
        return WebhookResult(200, "ignored")
    livemode = event.get("livemode")
    if expected_livemode is not None and isinstance(livemode, bool):
        if livemode != expected_livemode:
            LOGGER.warning("Ignored a %s-mode Stripe event", "live" if livemode else "test")
            return WebhookResult(200, "ignored: other mode")

    data = event.get("data")
    obj = data.get("object") if isinstance(data, Mapping) else None
    if event_type == REFUNDED_EVENT:
        if not isinstance(obj, Mapping) or not obj.get("id"):
            return WebhookResult(400, "no charge in event")
        refund = apply_refund(store, dict(obj))
        return WebhookResult(200, refund.outcome)

    session = obj
    if not isinstance(session, Mapping) or not session.get("id"):
        return WebhookResult(400, "no checkout session in event")

    status = status_from_session(session)
    outcome = apply_checkout(
        store, plans, status, failed=event_type == ASYNC_FAILED, source="webhook"
    )
    return WebhookResult(200, outcome.outcome)


def process_webhook(
    payload: bytes,
    signature_header: str | None,
    secret: str,
    store_provider: Callable[[], AccountStore],
    plans: dict[str, Plan],
    expected_livemode: bool | None = None,
    now: float | None = None,
) -> WebhookResult:
    """Verify, parse and handle one webhook request.

    ``store_provider`` is called only after the signature has been verified, so forged
    requests never touch the database.
    """
    if not secret:
        LOGGER.error("STRIPE_WEBHOOK_SECRET is not set; webhook refused")
        return WebhookResult(500, "not configured")
    try:
        verify_signature(payload, signature_header, secret, now=now)
    except SignatureError as exc:
        LOGGER.warning("Webhook signature rejected: %s", exc)
        return WebhookResult(400, "bad signature")
    try:
        event = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return WebhookResult(400, "bad body")
    if not isinstance(event, dict):
        return WebhookResult(400, "bad body")
    if event.get("type") not in HANDLED_EVENTS:
        return WebhookResult(200, "ignored")
    try:
        return handle_event(event, store_provider(), plans, expected_livemode)
    except DatabaseUnavailable:
        LOGGER.error("Webhook could not reach the database; Stripe will retry")
        return WebhookResult(503, "database unavailable")
    except Exception as exc:  # noqa: BLE001
        # Type only: the message could quote session data.
        LOGGER.error("Webhook handling failed (%s); Stripe will retry", type(exc).__name__)
        return WebhookResult(500, "error")
