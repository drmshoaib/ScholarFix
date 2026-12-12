"""First-party, cookie-less, pseudonymous usage counting.

``track`` stores an allow-listed event name, a salted hash of the signed-in user (or, for a
visitor, a random id that lives only as long as the browser session's server-side state),
a timestamp and a few numeric or enumerated properties. It never stores manuscript text,
filenames, finding wording or email addresses, sets no cookie and calls no third party.

Events are written by a background thread, so ``track`` never blocks the page, and every
error is swallowed and logged without data, so it never raises. Nothing is recorded until
``configure`` has given it a store.

``record_usage`` writes the cost of a rewrite synchronously, because it is accounting data;
it also never raises.
"""

from __future__ import annotations

import json
import logging
import math
import queue
import re
import secrets
import threading
from datetime import datetime, timezone
from typing import Any

from accounts.identity import hash_identity

LOGGER = logging.getLogger(__name__)

ALLOWED_EVENTS = frozenset(
    {
        "landing_view",
        "upload",
        "report_ok",
        "extract_failed",
        "rewrite_attempt",
        "rewrite_ok",
        "rewrite_failed",
        "checkout_started",
        "purchase_confirmed",
        "sign_in",
        "account_deleted",
        "finding_feedback",
    }
)

# Property names that may carry a number (or a yes/no).
NUMERIC_PROPS = frozenset(
    {
        "words",
        "pages",
        "chars",
        "findings",
        "high",
        "medium",
        "low",
        "references",
        "paragraphs",
        "passages",
        "failed",
        "seconds",
        "ms",
        "size_kb",
        "amount_total",
        "input_tokens",
        "output_tokens",
        "cost_micro_usd",
        "words_charged",
        "new_account",
        "useful",
        "cut",
        "attempt",
    }
)
# A check's category label, such as "Journal requirements": at most three words.
LABEL = "label"
# Property names that may carry a short token, with the values allowed (None: any single
# token, LABEL: a category label).
TOKEN_PROPS: dict[str, frozenset[str] | str | None] = {
    "file_type": frozenset({"pdf", "docx", "tex", "bib", "sample", "other"}),
    "severity": frozenset({"high", "medium", "low"}),
    "category": LABEL,
    "model": None,
    "plan_id": None,
    "currency": None,
    "source": frozenset({"return", "refresh", "webhook", "reconcile", "polling"}),
    "error": None,
    "step": None,
    "tone": None,
    "amount": None,
    "mode": frozenset({"test", "live", "unknown"}),
}
# A token is lower-case letters, digits and _ . - only; no spaces, so no sentences.
_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,39}$")
_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z-]*( [A-Za-z][A-Za-z-]*){0,2}$")
_FINDING_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_PROPS = 12
_QUEUE_SIZE = 2000

_lock = threading.Lock()
_state: dict[str, Any] = {"store": None, "salt": "", "synchronous": False}
_queue: queue.Queue = queue.Queue(maxsize=_QUEUE_SIZE)
_worker: threading.Thread | None = None


def configure(store: Any, salt: str, *, synchronous: bool = False) -> None:
    """Give analytics a store and the salt for user hashes.

    ``synchronous=True`` writes in the caller's thread, for scripts, the webhook and tests.
    """
    with _lock:
        _state.update(store=store, salt=salt or "", synchronous=synchronous)


def reset() -> None:
    """Forget the store (tests)."""
    flush(timeout=2.0)
    with _lock:
        _state.update(store=None, salt="", synchronous=False)


def user_hash(email: str | None) -> str | None:
    """The salted pseudonym analytics stores for an email."""
    if not email:
        return None
    return hash_identity(email, _state["salt"])


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _token(value: Any) -> str | None:
    """A single lower-case token, or ``None`` if the value holds spaces or other characters."""
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if _TOKEN_RE.match(value) else None


def _label(value: Any) -> str | None:
    """A category label of up to three words and 32 characters, as a token."""
    if not isinstance(value, str) or len(value.strip()) > 32:
        return None
    value = value.strip()
    return value.lower().replace(" ", "_") if _LABEL_RE.match(value) else None


def clean_props(props: dict[str, Any]) -> dict[str, Any]:
    """Keep only allowed property names with small numeric or enumerated values."""
    clean: dict[str, Any] = {}
    for key, value in props.items():
        if len(clean) >= _MAX_PROPS:
            break
        if key in NUMERIC_PROPS:
            if isinstance(value, bool):
                clean[key] = int(value)
            elif isinstance(value, int) and abs(value) < 10**12:
                clean[key] = value
            elif isinstance(value, float) and math.isfinite(value) and abs(value) < 10**12:
                clean[key] = round(value, 3)
        elif key in TOKEN_PROPS:
            allowed = TOKEN_PROPS[key]
            token = _label(value) if allowed == LABEL else _token(value)
            if token and (allowed in (None, LABEL) or token in allowed):
                clean[key] = token
    return clean


def _session_id() -> str | None:
    """A random id for this browser session, held in Streamlit's server-side session state."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        if get_script_run_ctx(suppress_warning=True) is None:
            return None
        import streamlit as st

        if "_analytics_session" not in st.session_state:
            st.session_state["_analytics_session"] = secrets.token_hex(8)
        return str(st.session_state["_analytics_session"])
    except Exception:  # noqa: BLE001 - analytics must never break the page
        return None


def _run_worker() -> None:
    while True:
        job = _queue.get()
        try:
            _write(job)
        finally:
            _queue.task_done()


def _ensure_worker() -> None:
    global _worker
    if _worker is not None and _worker.is_alive():
        return
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run_worker, name="analytics", daemon=True)
            _worker.start()


def _write(job: tuple) -> None:
    store = _state["store"]
    if store is None:
        return
    kind, arguments = job
    try:
        if kind == "event":
            store.insert_event(*arguments)
        elif kind == "feedback":
            store.insert_feedback(*arguments)
    except Exception as exc:  # noqa: BLE001
        # The exception type only: messages can quote the values that failed to insert.
        LOGGER.warning("Analytics write failed (%s)", type(exc).__name__)


def _submit(job: tuple) -> None:
    if _state["store"] is None:
        return
    if _state["synchronous"]:
        _write(job)
        return
    _ensure_worker()
    try:
        _queue.put_nowait(job)
    except queue.Full:
        LOGGER.warning("Analytics queue is full; an event was dropped")


def flush(timeout: float = 5.0) -> bool:
    """Wait up to ``timeout`` seconds for queued events to be written; returns whether done."""
    done = threading.Event()

    def wait() -> None:
        _queue.join()
        done.set()

    threading.Thread(target=wait, daemon=True).start()
    return done.wait(timeout)


def track(event: str, user_email: str | None = None, **props: Any) -> None:
    """Count one event. Never raises and never blocks.

    ``props`` may hold only the names in ``NUMERIC_PROPS`` and ``TOKEN_PROPS``; anything else,
    and any value that is not a small number or an allowed token, is dropped.
    """
    try:
        if event not in ALLOWED_EVENTS:
            LOGGER.warning("Analytics event not on the allow-list was dropped")
            return
        if _state["store"] is None:
            return
        payload = json.dumps(clean_props(props), sort_keys=True, separators=(",", ":"))
        _submit(("event", (event, user_hash(user_email), _session_id(), payload, _now())))
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Analytics tracking failed (%s)", type(exc).__name__)


def record_finding_feedback(
    finding_key: str,
    category: str,
    severity: str,
    useful: bool,
    user_email: str | None = None,
) -> None:
    """Record whether a finding was useful. ``finding_key`` is a short stable hash.

    The caller supplies the key (for example the first 16 hex characters of a SHA-256 of the
    check's name and the finding's position), never the finding's text.
    """
    try:
        if not isinstance(finding_key, str) or not _FINDING_KEY_RE.match(finding_key):
            LOGGER.warning("Finding feedback with an invalid key was dropped")
            return
        category_token = _label(category)
        if not category_token or severity not in {"high", "medium", "low"}:
            LOGGER.warning("Finding feedback with an invalid category or severity was dropped")
            return
        if _state["store"] is None:
            return
        session = _session_id()
        _submit(
            (
                "feedback",
                (finding_key, category_token, severity, bool(useful), user_hash(user_email),
                 session, _now()),
            )
        )
        track(
            "finding_feedback",
            user_email,
            category=category_token,
            severity=severity,
            useful=bool(useful),
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Finding feedback failed (%s)", type(exc).__name__)


def record_usage(
    user_email: str,
    words_charged: int,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cost_micro_usd: int,
) -> bool:
    """Record what one rewrite used and cost; returns whether it was stored. Never raises."""
    try:
        store = _state["store"]
        if store is None or not user_email:
            return False
        model_name = str(model or "unknown")[:100]
        store.record_usage(
            user_email,
            max(int(words_charged), 0),
            model_name,
            max(int(input_tokens), 0),
            max(int(output_tokens), 0),
            max(int(cost_micro_usd), 0),
        )
        return True
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Usage record failed (%s)", type(exc).__name__)
        return False
