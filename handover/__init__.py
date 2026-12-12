"""Keep the open manuscript across sign-in: temporary, single use and in memory only.

Signing in leaves the app: ``st.login`` sends the browser to ``/auth/login``, then to the
identity provider, then to ``/oauth2callback``, which redirects to the app's base URL. The
browser opens a new Streamlit session there, and the old session's state (the manuscript)
is not carried over.

So, when a visitor presses Sign in, ``stash`` keeps the uploaded bytes, name and label in
this process's memory under a random token for 15 minutes, and a first-party cookie set by
a short script carries the token across the redirect. When the new session starts, the app
reads the cookie from ``st.context.cookies``, ``claim`` returns the document and deletes it
at once, and a second script clears the cookie. Nothing is written to disk, a token works
once, and expired entries are purged on every call.

This works while one server process serves the app, as on Streamlit Community Cloud. If
the stash is missing (another process, a restart, more than 15 minutes), the visitor simply
uploads the file again, as before.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass

TTL_SECONDS = 15 * 60
MAX_DOCUMENT_BYTES = 30 * 1024 * 1024  # above the 25 MB upload limit
MAX_TOTAL_BYTES = 200 * 1024 * 1024
COOKIE_NAME = "scholarfix_handover"
# Time for the browser to run the cookie script before the sign-in redirect is sent.
COOKIE_SETTLE_SECONDS = 0.8
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")


@dataclass
class _Entry:
    name: str
    data: bytes
    label: str | None
    expires_at: float


class HandoverStore:
    """Process-level, size-capped, expiring store of documents waiting for their owner."""

    def __init__(
        self,
        ttl: float = TTL_SECONDS,
        max_bytes: int = MAX_DOCUMENT_BYTES,
        max_total_bytes: int = MAX_TOTAL_BYTES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl
        self._max_bytes = max_bytes
        self._max_total = max_total_bytes
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            self._purge_locked()
            return len(self._entries)

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return sum(len(entry.data) for entry in self._entries.values())

    def _purge_locked(self) -> int:
        now = self._clock()
        stale = [token for token, entry in self._entries.items() if entry.expires_at <= now]
        for token in stale:
            del self._entries[token]
        return len(stale)

    def purge(self) -> int:
        """Drop expired entries; returns how many were dropped."""
        with self._lock:
            return self._purge_locked()

    def stash(self, name: str, data: bytes, label: str | None = None) -> str | None:
        """Keep a document and return its token, or ``None`` if it is too large."""
        if not name or not isinstance(data, bytes | bytearray) or not data:
            return None
        if len(data) > self._max_bytes:
            return None
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._purge_locked()
            # Make room by dropping the oldest entries; a new sign-in matters more.
            while self._entries and (
                sum(len(entry.data) for entry in self._entries.values()) + len(data)
                > self._max_total
            ):
                self._entries.popitem(last=False)
            self._entries[token] = _Entry(name, bytes(data), label, self._clock() + self._ttl)
        return token

    def claim(self, token: str | None) -> tuple[str, bytes, str | None] | None:
        """Return the document for ``token`` and forget it; ``None`` if absent or expired."""
        if not valid_token(token):
            return None
        with self._lock:
            self._purge_locked()
            entry = self._entries.pop(token, None)
        if entry is None:
            return None
        return entry.name, entry.data, entry.label


_STORE = HandoverStore()


def valid_token(token: object) -> bool:
    """Whether ``token`` has the shape of a token ``stash`` issues."""
    return isinstance(token, str) and bool(_TOKEN_RE.match(token))


def stash(name: str, data: bytes, label: str | None = None) -> str | None:
    """Keep the open document for 15 minutes; returns a token, or ``None`` if refused."""
    return _STORE.stash(name, data, label)


def claim(token: str | None) -> tuple[str, bytes, str | None] | None:
    """Take back a stashed document once: ``(name, data, label)`` or ``None``."""
    return _STORE.claim(token)


def token_from_cookies(cookies: Mapping[str, str] | None) -> str | None:
    """The hand-over token from the request cookies, if one of the right shape is there."""
    if not cookies:
        return None
    try:
        token = cookies.get(COOKIE_NAME)
    except Exception:  # noqa: BLE001 - a cookie mapping that cannot be read holds no token
        return None
    return token if valid_token(token) else None


def set_cookie_script(token: str) -> str:
    """A script that stores the token in a first-party cookie for 15 minutes."""
    if not valid_token(token):
        raise ValueError("Not a hand-over token.")
    return (
        "<script>(function(){var c='"
        f"{COOKIE_NAME}={token}; Max-Age={TTL_SECONDS}; Path=/; SameSite=Lax"
        "';if(location.protocol==='https:'){c+='; Secure';}document.cookie=c;})();</script>"
    )


def clear_cookie_script() -> str:
    """A script that deletes the hand-over cookie."""
    return (
        "<script>(function(){var c='"
        f"{COOKIE_NAME}=; Max-Age=0; Path=/; SameSite=Lax"
        "';if(location.protocol==='https:'){c+='; Secure';}document.cookie=c;})();</script>"
    )
