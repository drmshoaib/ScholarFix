"""Word-allowance ledger stored in SQLite or PostgreSQL.

Each account is an email address with a ledger of word credits and charges.
The balance is the sum of the ledger, so every change is auditable and a
credit with a reference (a payment, the free trial) can be applied only once.

SQLite is the default and suits a single server with a persistent disk. Hosts
whose disk is wiped on restart, such as Streamlit Community Cloud, need
PostgreSQL, chosen by passing a ``postgresql://`` URL to ``open_store``.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Tables shared by both backends; {id_column} is filled in per dialect.
_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS ledger (
        {id_column},
        email TEXT NOT NULL,
        delta INTEGER NOT NULL,
        reason TEXT NOT NULL,
        ref TEXT UNIQUE,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS ledger_email ON ledger (email)",
    """
    CREATE TABLE IF NOT EXISTS pending_checkouts (
        session_id TEXT PRIMARY KEY,
        email TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
)

_POSTGRES_SCHEMES = ("postgresql://", "postgres://")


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


class _SqliteDialect:
    """SQLite: a local file, with charges serialised by a write lock on the whole database."""

    name = "sqlite"
    id_column = "id INTEGER PRIMARY KEY AUTOINCREMENT"

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        # isolation_level=None leaves transactions to explicit BEGIN/COMMIT.
        return sqlite3.connect(self.path, timeout=10, isolation_level=None)

    def sql(self, statement: str) -> str:
        return statement

    def begin_account_transaction(self, connection: sqlite3.Connection, email: str) -> None:
        # BEGIN IMMEDIATE takes the write lock at once, so a second charge waits until the
        # first has committed and then reads the reduced balance.
        connection.execute("BEGIN IMMEDIATE")

    def create_schema(self, connection: sqlite3.Connection) -> None:
        for statement in _SCHEMA:
            connection.execute(statement.format(id_column=self.id_column))


class _PostgresDialect:
    """PostgreSQL, for hosts without a persistent disk. Needs psycopg 3."""

    name = "postgresql"
    id_column = "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"

    def __init__(self, database_url: str) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL points to PostgreSQL but psycopg is not installed. "
                "Install it with: pip install 'psycopg[binary]'"
            ) from exc
        self._psycopg = psycopg
        self._url = database_url

    def __repr__(self) -> str:
        # The URL holds the database password, so it is never shown.
        return "_PostgresDialect(<DATABASE_URL>)"

    def connect(self) -> Any:
        return self._psycopg.connect(self._url, autocommit=True, connect_timeout=10)

    def sql(self, statement: str) -> str:
        # The shared SQL uses ? placeholders and contains no literal ? or %.
        return statement.replace("?", "%s")

    def begin_account_transaction(self, connection: Any, email: str) -> None:
        # A transaction-scoped advisory lock keyed on the email serialises charges to one
        # account without blocking other accounts, and is released by COMMIT or ROLLBACK.
        # There is no accounts table to row-lock, and SELECT ... FOR UPDATE on the ledger
        # cannot lock rows that do not exist yet, so the advisory lock is the simplest
        # correct choice. A hashtext collision between two emails only makes them queue.
        # Under READ COMMITTED the balance query that follows sees the previous charge.
        connection.execute("BEGIN")
        connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (email,))

    def create_schema(self, connection: Any) -> None:
        # CREATE TABLE IF NOT EXISTS can still fail when two processes run it together.
        connection.execute("BEGIN")
        try:
            # An arbitrary fixed key, so processes starting at once create the tables in turn.
            connection.execute("SELECT pg_advisory_xact_lock(7311204)")
            for statement in _SCHEMA:
                connection.execute(statement.format(id_column=self.id_column))
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise


class AccountStore:
    """Ledger store. A connection is opened per operation, so it is thread-safe.

    ``AccountStore(path)`` keeps the ledger in a SQLite file. Use ``open_store`` to choose
    PostgreSQL when a database URL is configured.
    """

    def __init__(self, path: Path | str | None = None, *, dialect: Any = None) -> None:
        if dialect is None:
            if path is None:
                raise ValueError("AccountStore needs a SQLite path or a dialect.")
            dialect = _SqliteDialect(path)
        self._dialect = dialect
        with closing(self._connect()) as connection:
            dialect.create_schema(connection)

    @property
    def backend(self) -> str:
        """Name of the database in use: ``sqlite`` or ``postgresql``."""
        return self._dialect.name

    def _connect(self) -> Any:
        return self._dialect.connect()

    def _execute(self, connection: Any, statement: str, params: tuple = ()) -> Any:
        return connection.execute(self._dialect.sql(statement), params)

    def balance(self, email: str) -> int:
        """Words the account has left."""
        with closing(self._connect()) as connection:
            row = self._execute(
                connection,
                "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?",
                (normalise_email(email),),
            ).fetchone()
        return int(row[0])

    def add_words(self, email: str, words: int, reason: str, ref: str | None = None) -> bool:
        """Credit words. With ``ref``, the credit is applied once; returns whether it was new."""
        if words <= 0:
            raise ValueError("A credit must be a positive number of words.")
        # The UNIQUE ref makes a repeated credit insert nothing, however many sessions try it.
        with closing(self._connect()) as connection:
            cursor = self._execute(
                connection,
                "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (normalise_email(email), words, reason, ref, _now()),
            )
            return cursor.rowcount == 1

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
            self._dialect.begin_account_transaction(connection, email)
            try:
                available = int(
                    self._execute(
                        connection,
                        "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?",
                        (email,),
                    ).fetchone()[0]
                )
                if available < words:
                    raise InsufficientBalance(f"{words} words needed, {available} available.")
                self._execute(
                    connection,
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
            rows = self._execute(
                connection,
                "SELECT delta, reason, created_at FROM ledger WHERE email = ? "
                "ORDER BY id DESC LIMIT ?",
                (normalise_email(email), limit),
            ).fetchall()
        return [LedgerEntry(delta=row[0], reason=row[1], created_at=row[2]) for row in rows]

    def add_pending_checkout(self, session_id: str, email: str, plan_id: str) -> None:
        """Remember a checkout that has been started but not yet settled."""
        with closing(self._connect()) as connection:
            self._execute(
                connection,
                "INSERT INTO pending_checkouts (session_id, email, plan_id, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (session_id, normalise_email(email), plan_id, _now()),
            )

    def pending_checkouts(self, email: str) -> list[str]:
        """Checkout session ids started by the account and not yet settled."""
        with closing(self._connect()) as connection:
            rows = self._execute(
                connection,
                "SELECT session_id FROM pending_checkouts WHERE email = ? "
                "ORDER BY created_at, session_id",
                (normalise_email(email),),
            ).fetchall()
        return [row[0] for row in rows]

    def remove_pending_checkout(self, session_id: str) -> None:
        """Forget a checkout that has been settled or has expired."""
        with closing(self._connect()) as connection:
            self._execute(
                connection, "DELETE FROM pending_checkouts WHERE session_id = ?", (session_id,)
            )


def open_store(database_url: str | None, sqlite_path: Path | str) -> AccountStore:
    """Open the ledger in PostgreSQL if ``database_url`` is set, otherwise in SQLite.

    The URL is never included in an error message, because it holds the password.
    """
    url = (database_url or "").strip()
    if not url:
        return AccountStore(sqlite_path)
    if not url.lower().startswith(_POSTGRES_SCHEMES):
        raise ValueError(
            "DATABASE_URL must be a PostgreSQL URL starting with postgresql:// "
            "(or postgres://). Leave it blank to use the local SQLite ledger."
        )
    return AccountStore(dialect=_PostgresDialect(url))
