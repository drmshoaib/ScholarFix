"""Stripe webhook endpoint, deployed apart from the Streamlit app.

Streamlit cannot receive webhooks, so this small Starlette app does: ``POST /stripe/webhook``
credits paid Checkout Sessions through the same idempotent path as the app and removes the
unspent words of refunded ones, and ``GET /health`` reports that the process is up and
whether the database answers.

Run it with:

    uvicorn webhook_app:app --host 0.0.0.0 --port 8000

or ``python webhook_app.py``, which reads the port from ``PORT``. It needs the same
``DATABASE_URL``, ``APP_ENV`` and ``ANALYTICS_SALT`` as the app, plus
``STRIPE_WEBHOOK_SECRET``. It needs no Stripe API key. With ``APP_ENV=production`` it refuses
to start without ``DATABASE_URL`` or ``STRIPE_WEBHOOK_SECRET``, and never writes to SQLite.
See docs/DEPLOYMENT_GUIDE.md.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

import analytics
import config
from accounts.store import AccountStore, DatabaseUnavailable, open_store
from analytics.monitoring import init_monitoring
from billing.plans import Plan, load_plans
from billing.webhook import WebhookResult, process_webhook

try:
    from starlette.applications import Starlette
    from starlette.concurrency import run_in_threadpool
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
except ImportError as exc:  # pragma: no cover - Starlette ships with Streamlit
    raise SystemExit(
        "webhook_app.py needs Starlette: pip install -r requirements-webhook.txt"
    ) from exc

LOGGER = logging.getLogger("scholarfix.webhook")
MAX_BODY_BYTES = 512 * 1024  # Checkout Session events are a few kilobytes


def _default_store_factory() -> Callable[[], AccountStore]:
    lock = threading.Lock()
    holder: dict[str, AccountStore] = {}

    def factory() -> AccountStore:
        # In production a payment credited to a local SQLite file would never reach the app,
        # so without DATABASE_URL every webhook is answered 503 and Stripe retries (ACC-5).
        if config.IS_PRODUCTION and not config.DATABASE_URL:
            raise DatabaseUnavailable("DATABASE_URL is not set.")
        with lock:
            if "store" not in holder:
                store = open_store(
                    config.DATABASE_URL, config.DB_PATH,
                    connect_timeout=config.DATABASE_CONNECT_TIMEOUT,
                )
                analytics.configure(store, config.ANALYTICS_SALT, synchronous=True)
                holder["store"] = store
            return holder["store"]

    return factory


def create_app(
    store_factory: Callable[[], AccountStore] | None = None,
    secret: str | None = None,
    plans: dict[str, Plan] | None = None,
    expected_livemode: bool | None = None,
) -> Starlette:
    """Build the webhook app; the arguments replace configuration in tests."""
    store_factory = store_factory or _default_store_factory()
    secret = config.STRIPE_WEBHOOK_SECRET if secret is None else secret
    if plans is None:
        plans = load_plans(config.BILLING_PLANS_PATH, config.STRIPE_PRICE_IDS)
    if expected_livemode is None:
        expected_livemode = config.IS_PRODUCTION

    async def stripe_webhook(request: Request) -> JSONResponse:
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            return JSONResponse({"result": "too large"}, status_code=413)
        result: WebhookResult = await run_in_threadpool(
            process_webhook,
            body,
            request.headers.get("stripe-signature"),
            secret,
            store_factory,
            plans,
            expected_livemode,
        )
        return JSONResponse({"result": result.reason}, status_code=result.status)

    async def health(_request: Request) -> JSONResponse:
        def check() -> tuple[str, str | None]:
            try:
                store = store_factory()
                store.ping()
                return "ok", store.backend
            except DatabaseUnavailable:
                return "unavailable", None
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("Health check failed (%s)", type(exc).__name__)
                return "error", None

        database, backend = await run_in_threadpool(check)
        # 200 while the process is up; a database outage is reported but is not a reason
        # for the host to restart this process. "backend" says which database the payments
        # go to: in production it must be "postgresql".
        return JSONResponse(
            {"status": "ok", "database": database, "backend": backend,
             "configured": bool(secret)}
        )

    return Starlette(
        routes=[
            Route("/stripe/webhook", stripe_webhook, methods=["POST"]),
            Route("/health", health, methods=["GET"]),
        ]
    )


def _startup() -> Starlette:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    init_monitoring(config.SENTRY_DSN, config.APP_ENV, component="webhook")
    problems = config.webhook_problems(config.APP_ENV)
    for problem in problems:
        LOGGER.log(logging.ERROR if problem.critical else logging.WARNING,
                   "Configuration: %s", problem)
    critical = [problem for problem in problems if problem.critical]
    if critical:
        # Production without its database or signing secret would acknowledge payments it
        # cannot record where the app reads them, so the service does not start (ACC-5).
        raise SystemExit(
            "webhook_app cannot start because some settings are missing or unsafe: "
            + " ".join(str(problem) for problem in critical)
        )
    return create_app()


app = _startup()


if __name__ == "__main__":  # pragma: no cover - manual run
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
