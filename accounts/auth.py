"""Streamlit sign-in helpers: read the identity token's claims and the [auth] secrets."""

from __future__ import annotations

from accounts.identity import email_from_identity


def auth_configured() -> bool:
    """Whether the Streamlit secrets hold an ``[auth]`` block for ``st.login``."""
    try:
        import streamlit as st

        return "auth" in st.secrets
    except Exception:  # noqa: BLE001 - no secrets file, or secrets that cannot be parsed
        return False


def auth_cookie_secret() -> str | None:
    """The ``cookie_secret`` of the ``[auth]`` secrets, or ``None`` if it cannot be read.

    For the production start-up check only: the value is never logged or shown.
    """
    try:
        import streamlit as st

        auth = st.secrets.get("auth")
        value = auth.get("cookie_secret") if auth is not None else None
    except Exception:  # noqa: BLE001 - no secrets file, or secrets that cannot be parsed
        return None
    return None if value is None else str(value)


def signed_in() -> bool:
    """Whether the browser session carries a signed-in identity."""
    try:
        import streamlit as st

        return bool(st.user.is_logged_in)
    except Exception:  # noqa: BLE001 - sign-in not configured
        return False


def identity_email() -> str | None:
    """The verified email from the identity token (``st.user``), or ``None``.

    Only the ``email`` claim is used; an address marked ``email_verified: false`` is refused.
    """
    try:
        import streamlit as st

        if not st.user.is_logged_in:
            return None
        claims = {"email": st.user.get("email")}
        if "email_verified" in st.user:
            claims["email_verified"] = st.user.get("email_verified")
        return email_from_identity(claims)
    except Exception:  # noqa: BLE001 - sign-in not configured
        return None
