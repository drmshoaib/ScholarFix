"""Word-allowance ledger stored in SQLite.

Each account is an email address with a ledger of word credits and charges.
The balance is the sum of the ledger, so every change is auditable and a
credit with a reference (a payment, the free trial) can be applied only once.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    ref TEXT UNIQUE,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ledger_email ON ledger (email);
CREATE TABLE IF NOT EXISTS pending_checkouts (
    session_id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class InsufficientBalance(RuntimeError):
    """Raised when a charge exceeds the account's balance."""


@dataclass(frozen=True)
class LedgerEntry:
    """One credit (positive) or charge (negative) of words."""

    delta: int
    reason: str
    created_at: str


def normalise_email(email: str) -> str:
    """Canonical form of an account email."""
    return email.strip().lower()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class AccountStore:
    """SQLite-backed store. A connection is opened per operation, so it is thread-safe."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as connection, connection:
            connection.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10, isolation_level=None)

    def balance(self, email: str) -> int:
        """Words the account has left."""
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?",
                (normalise_email(email),),
            ).fetchone()
        return int(row[0])

    def add_words(self, email: str, words: int, reason: str, ref: str | None = None) -> bool:
        """Credit words. With ``ref``, the credit is applied once; returns whether it was new."""
        if words <= 0:
            raise ValueError("A credit must be a positive number of words.")
        try:
            with closing(self._connect()) as connection:
                connection.execute(
                    "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (normalise_email(email), words, reason, ref, _now()),
                )
        except sqlite3.IntegrityError:
            return False
        return True

    def ensure_trial(self, email: str, words: int) -> bool:
        """Grant the free trial allowance once per account."""
        if words <= 0:
            return False
        email = normalise_email(email)
        return self.add_words(email, words, "Free trial", ref=f"trial:{email}")

    def charge(self, email: str, words: int, reason: str) -> int:
        """Deduct words and return the new balance. Raises ``InsufficientBalance`` if short."""
        if words <= 0:
            return self.balance(email)
        email = normalise_email(email)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                available = int(
                    connection.execute(
                        "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?", (email,)
                    ).fetchone()[0]
                )
                if available < words:
                    raise InsufficientBalance(f"{words} words needed, {available} available.")
                connection.execute(
                    "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                    "VALUES (?, ?, ?, NULL, ?)",
                    (email, -words, reason, _now()),
                )
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        return available - words

    def history(self, email: str, limit: int = 20) -> list[LedgerEntry]:
        """Most recent ledger entries, newest first."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT delta, reason, created_at FROM ledger WHERE email = ? "
                "ORDER BY id DESC LIMIT ?",
                (normalise_email(email), limit),
            ).fetchall()
        return [LedgerEntry(delta=row[0], reason=row[1], created_at=row[2]) for row in rows]

    def add_pending_checkout(self, session_id: str, email: str, plan_id: str) -> None:
        """Remember a checkout that has been started but not yet settled."""
        with closing(self._connect()) as connection:
            connection.execute(
                "INSERT OR IGNORE INTO pending_checkouts (session_id, email, plan_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (session_id, normalise_email(email), plan_id, _now()),
            )

    def pending_checkouts(self, email: str) -> list[str]:
        """Checkout session ids started by the account and not yet settled."""
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT session_id FROM pending_checkouts WHERE email = ? ORDER BY created_at",
                (normalise_email(email),),
            ).fetchall()
        return [row[0] for row in rows]

    def remove_pending_checkout(self, session_id: str) -> None:
        """Forget a checkout that has been settled or has expired."""
        with closing(self._connect()) as connection:
            connection.execute("DELETE FROM pending_checkouts WHERE session_id = ?", (session_id,))
