"""Credit paid Stripe Checkout Sessions that hold no credit yet.

Usage:

    python scripts/reconcile_payments.py              # dry run: report, change nothing
    python scripts/reconcile_payments.py --apply      # credit and record what it finds
    python scripts/reconcile_payments.py --days 30    # look further back (default 7)

It lists the Checkout Sessions created in the period through the Stripe API, skips those
this app did not create (no plan_id in their metadata), and for each paid session checks
the ledger. A paid session with no credit is credited through the same idempotent function
as the app and the webhook, so running it twice, or alongside them, credits nothing twice.
Expired sessions still recorded as open are marked expired.

It uses STRIPE_SECRET_KEY, DATABASE_URL and APP_ENV from the environment or .env, and
refuses a live key unless APP_ENV is production. It prints session ids, plans and word
counts, never email addresses.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import analytics  # noqa: E402
import config  # noqa: E402
from accounts.store import DatabaseUnavailable, open_store  # noqa: E402
from billing.plans import load_plans  # noqa: E402
from billing.service import NEEDS_ATTENTION, reconcile_checkouts  # noqa: E402
from billing.stripe_gateway import BillingError, StripeGateway  # noqa: E402


def run(store, gateway, plans, days: int, apply: bool, out=print) -> int:
    """Reconcile the last ``days`` days; returns a process exit code."""
    since = int(time.time()) - days * 86_400
    items = reconcile_checkouts(store, gateway.recent_checkouts(since), plans, apply=apply)
    mode = "Applied" if apply else "Dry run (nothing changed; add --apply to credit)"
    out(f"{mode}. Stripe mode: {gateway.mode}. Period: last {days} days.")
    if not items:
        out("Every paid session is credited. Nothing to do.")
        return 0
    attention = 0
    for item in items:
        words = f" {item.words:,} words" if item.words else ""
        out(f"  {item.session_id}  {item.plan_id or '-'}  {item.state}  ->  {item.action}{words}")
        attention += item.action in NEEDS_ATTENTION
    if attention:
        out(f"{attention} session(s) need attention: see the log and the Stripe dashboard.")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Credit paid Checkout Sessions not yet credited.")
    parser.add_argument("--apply", action="store_true", help="credit; without it, report only")
    parser.add_argument("--days", type=int, default=7, help="how far back to look (default 7)")
    args = parser.parse_args(argv)
    if args.days < 1 or args.days > 400:
        parser.error("--days must be between 1 and 400")

    if not config.STRIPE_SECRET_KEY:
        print("Error: STRIPE_SECRET_KEY is not set.")
        return 2
    if config.IS_PRODUCTION and not config.DATABASE_URL:
        # Credits written to a local SQLite file would never reach the app (ACC-5).
        print("Error: DATABASE_URL is not set. In production the ledger is in PostgreSQL.")
        return 2
    try:
        gateway = StripeGateway(config.STRIPE_SECRET_KEY, app_env=config.APP_ENV)
        store = open_store(
            config.DATABASE_URL, config.DB_PATH, connect_timeout=config.DATABASE_CONNECT_TIMEOUT
        )
    except BillingError as exc:
        print(f"Error: {exc}")
        return 2
    except DatabaseUnavailable as exc:
        print(f"Error: {exc}")
        return 2
    analytics.configure(store, config.ANALYTICS_SALT, synchronous=True)
    plans = load_plans(config.BILLING_PLANS_PATH, config.STRIPE_PRICE_IDS)
    try:
        return run(store, gateway, plans, args.days, args.apply)
    except BillingError:
        print("Error: Stripe could not be reached or refused the request.")
        return 2
    except DatabaseUnavailable as exc:
        print(f"Error: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
