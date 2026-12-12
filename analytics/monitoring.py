"""Optional error monitoring with Sentry, scrubbed so no manuscript text can leave.

When ``SENTRY_DSN`` is set and ``sentry_sdk`` is installed, errors are sent to Sentry with
``send_default_pii=False`` and a ``before_send`` hook that keeps only the exception types and
stack frames. It drops request bodies, cookies, headers and query strings, local variables,
log-message arguments, breadcrumb text and exception messages, any of which could quote a
manuscript, a filename or a finding. Without a DSN the app logs through ``logging`` as before.
Sentry has a free plan that suits an app of this size; check its current limits.
"""

from __future__ import annotations

import logging
from typing import Any

LOGGER = logging.getLogger(__name__)

REDACTED = "[removed]"
_initialised: dict[str, bool] = {}


def _scrub_frames(stacktrace: Any) -> None:
    if not isinstance(stacktrace, dict):
        return
    for frame in stacktrace.get("frames") or []:
        if isinstance(frame, dict):
            frame.pop("vars", None)


def scrub_event(event: dict[str, Any], hint: Any = None) -> dict[str, Any]:
    """``before_send`` hook: keep exception types and stack frames, drop anything textual."""
    request = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "cookies", "headers", "query_string", "env"):
            request.pop(key, None)
        if isinstance(request.get("url"), str):
            request["url"] = request["url"].split("?", 1)[0]

    for container in ("exception", "threads"):
        values = (event.get(container) or {}).get("values") or []
        for value in values:
            if not isinstance(value, dict):
                continue
            if container == "exception" and "value" in value:
                value["value"] = REDACTED
            _scrub_frames(value.get("stacktrace"))
    _scrub_frames(event.get("stacktrace"))

    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        # Keep the format string written in the code; drop the arguments and the result.
        logentry.pop("params", None)
        logentry.pop("formatted", None)
    if isinstance(event.get("message"), str):
        event["message"] = REDACTED

    breadcrumbs = event.get("breadcrumbs")
    values = breadcrumbs.get("values") if isinstance(breadcrumbs, dict) else breadcrumbs
    if isinstance(values, list):
        for crumb in values:
            if isinstance(crumb, dict):
                scrub_breadcrumb(crumb)

    for key in ("extra", "user", "contexts_extra"):
        event.pop(key, None)
    contexts = event.get("contexts")
    if isinstance(contexts, dict):
        # Runtime, OS and trace contexts are kept; anything set by the app is dropped.
        for name in list(contexts):
            if name not in {"runtime", "os", "trace", "device", "app"}:
                contexts.pop(name, None)
    return event


def scrub_breadcrumb(crumb: dict[str, Any], hint: Any = None) -> dict[str, Any]:
    """``before_breadcrumb`` hook: keep the category, level and time; drop message and data."""
    crumb.pop("message", None)
    crumb.pop("data", None)
    return crumb


def init_monitoring(dsn: str, app_env: str, component: str = "app") -> bool:
    """Start Sentry once per process if a DSN is set and the SDK is installed."""
    if _initialised.get(component):
        return True
    if not dsn:
        LOGGER.info("Error monitoring is off (no SENTRY_DSN); errors go to the log only")
        return False
    try:
        import sentry_sdk
    except ImportError:
        LOGGER.warning("SENTRY_DSN is set but sentry-sdk is not installed; monitoring is off")
        return False

    options: dict[str, Any] = {
        "dsn": dsn,
        "environment": app_env,
        "send_default_pii": False,
        "before_send": scrub_event,
        "before_breadcrumb": scrub_breadcrumb,
        "include_local_variables": False,
        "max_request_body_size": "never",
        "traces_sample_rate": 0.0,
    }
    # Local variables can hold manuscript text, so an SDK that cannot leave them out is not
    # started at all (ACC-14).
    essential = ("dsn", "environment", "send_default_pii", "before_send", "before_breadcrumb",
                 "include_local_variables")
    try:
        try:
            sentry_sdk.init(**options)
        except TypeError:
            # An SDK version without some of the optional settings: keep the essential ones.
            sentry_sdk.init(**{key: options[key] for key in essential})
    except Exception as exc:  # noqa: BLE001 - monitoring must not stop the app
        LOGGER.warning("Sentry could not start (%s); monitoring is off", type(exc).__name__)
        return False
    try:
        sentry_sdk.set_tag("component", component)
    except Exception:  # noqa: BLE001
        pass
    _initialised[component] = True
    LOGGER.info("Error monitoring is on")
    return True
