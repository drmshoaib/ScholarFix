"""Who the visitor is, taken from the identity token, and pseudonyms for stored records."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from typing import Any

# Used only when ANALYTICS_SALT is unset, which configuration validation forbids in production.
DEVELOPMENT_SALT = "scholarfix-development-salt"
DELETED_PREFIX = "deleted:"


def normalise_email(email: str) -> str:
    """Canonical form of an account email."""
    return email.strip().lower()


def _is_false(value: Any) -> bool:
    if isinstance(value, bool):
        return value is False
    if isinstance(value, str):
        return value.strip().lower() in {"false", "0", "no"}
    return False


def email_from_identity(info: Mapping[str, Any] | None) -> str | None:
    """The account email from the identity token's claims, or ``None``.

    Only the ``email`` claim is used. An address the provider marks as unverified
    (``email_verified`` present and false) is refused, as is a missing or malformed one.
    """
    if not info:
        return None
    email = info.get("email")
    if not isinstance(email, str):
        return None
    email = normalise_email(email)
    local, _, domain = email.partition("@")
    if not local or "." not in domain or len(email) > 320 or any(c.isspace() for c in email):
        return None
    if "email_verified" in info and _is_false(info.get("email_verified")):
        return None
    return email


def hash_identity(email: str, salt: str) -> str:
    """A salted, one-way pseudonym for an email: 32 hexadecimal characters.

    HMAC-SHA256 keyed with the salt, so the pseudonym cannot be recomputed from a list of
    addresses without the salt.
    """
    key = (salt or DEVELOPMENT_SALT).encode("utf-8")
    digest = hmac.new(key, normalise_email(email).encode("utf-8"), hashlib.sha256)
    return digest.hexdigest()[:32]
