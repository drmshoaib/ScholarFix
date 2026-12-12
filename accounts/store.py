"""Word-allowance ledger, purchases, usage and analytics, stored in SQLite or PostgreSQL.

Each account is an email address with a ledger of word credits and charges.
The balance is the sum of the ledger, so every change is auditable and a
credit with a reference (a payment, the free trial) can be applied only once.

SQLite is the default and suits a single server with a persistent disk. Hosts
whose disk is wiped on restart, such as Streamlit Community Cloud, need
PostgreSQL, chosen by passing a ``postgresql://`` URL to ``open_store``.

The schema is created and upgraded by the versioned migrations in
``accounts.migrations`` whenever a store is opened.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from accounts.identity import DELETED_PREFIX, normalise_email
from accounts.migrations import apply_migrations

__all__ = [
    "AccountStore",
    "DatabaseUnavailable",
    "InsufficientBalance",
    "LedgerEntry",
    "PurchaseRecord",
    "RefundRecord",
    "Reservation",
    "normalise_email",
    "open_store",
]

_POSTGRES_SCHEMES = ("postgresql://", "postgres://")
DEFAULT_CONNECT_TIMEOUT = 5
# After a failed connection, further attempts fail at once for this many seconds, so pages
# keep loading quickly (without accounts) while the database is down.
RETRY_AFTER_SECONDS = 20.0

# Purchase states in the order they may move; a purchase never moves to a lower rank, so an
# event that arrives late cannot undo a later one. 'credited' is final.
PURCHASE_RANK = {"open": 0, "processing": 1, "failed": 2, "expired": 2, "credited": 3}


class InsufficientBalance(RuntimeError):
    """Raised when a charge exceeds the account's balance."""

    def __init__(self, needed: int, available: int) -> None:
        super().__init__(f"{needed} words needed, {available} available.")
        self.needed = needed
        self.available = available


class DatabaseUnavailable(RuntimeError):
    """Raised when the database cannot be reached. The message is safe to show."""

    def __init__(self, message: str = "The account database is not available just now.") -> None:
        super().__init__(message)


@dataclass(frozen=True)
class LedgerEntry:
    """One credit (positive) or charge (negative) of words."""

    delta: int
    reason: str
    created_at: str


@dataclass(frozen=True)
class Reservation:
    """Words held for one rewrite request before it is sent.

    The ledger holds them as a charge with the reference ``reserve:<id>``; the unused part
    goes back once, as a credit with the reference ``release:<id>``.
    """

    id: str
    words: int
    balance: int  # words left once the reservation was made


@dataclass(frozen=True)
class PurchaseRecord:
    """One Stripe Checkout Session and where it stands."""

    stripe_session_id: str
    email: str
    plan_id: str
    words: int
    status: str
    amount_total: int | None
    currency: str | None
    created_at: str
    credited_at: str | None
    payment_intent: str | None = None
    refunded_amount: int | None = None
    refunded_words: int | None = None


@dataclass(frozen=True)
class RefundRecord:
    """What ``record_refund`` did with one refund notice."""

    session_id: str
    words_removed: int  # taken from the balance now
    refunded_words: int  # words of the pack covered by all refunds so far
    new: bool  # False when the notice repeats or predates one already recorded


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _payment_lock(payment_intent: str) -> str:
    """The lock key that serialises a credit and an early refund of one payment."""
    return f"payment:{payment_intent}"


def _refunded_words(words: int, amount: int, amount_refunded: int, fully_refunded: bool) -> int:
    """Words of a pack covered by refunds totalling ``amount_refunded`` of ``amount``.

    All of them for a full refund, otherwise in proportion to the amount, rounded down.
    """
    if fully_refunded or amount <= 0 or amount_refunded >= amount:
        return words
    return words * max(amount_refunded, 0) // amount


class _SqliteDialect:
    """SQLite: a local file, with writes serialised by a lock on the whole database."""

    name = "sqlite"
    placeholder = "?"
    operational_errors: tuple[type[BaseException], ...] = (sqlite3.OperationalError,)

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DatabaseUnavailable(
                "The folder for the account database cannot be created."
            ) from exc

    def connect(self) -> sqlite3.Connection:
        # isolation_level=None leaves transactions to explicit BEGIN/COMMIT.
        return sqlite3.connect(self.path, timeout=10, isolation_level=None)

    def sql(self, statement: str) -> str:
        return statement

    def begin_account_transaction(self, connection: sqlite3.Connection, key: str) -> None:
        # BEGIN IMMEDIATE takes the write lock at once, so a second charge waits until the
        # first has committed and then reads the reduced balance.
        connection.execute("BEGIN IMMEDIATE")

    def lock(self, connection: sqlite3.Connection, key: str) -> None:
        # The transaction already holds the database's only write lock.
        return None

    def begin_migration(self, connection: sqlite3.Connection) -> None:
        connection.execute("BEGIN IMMEDIATE")


class _PostgresDialect:
    """PostgreSQL, for hosts without a persistent disk. Needs psycopg 3."""

    name = "postgresql"
    placeholder = "%s"

    def __init__(self, database_url: str, connect_timeout: int = DEFAULT_CONNECT_TIMEOUT) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "DATABASE_URL points to PostgreSQL but psycopg is not installed. "
                "Install it with: pip install 'psycopg[binary]'"
            ) from exc
        self._psycopg = psycopg
        self._url = database_url
        self._timeout = max(int(connect_timeout), 1)
        self.operational_errors = (psycopg.OperationalError, psycopg.InterfaceError)

    def __repr__(self) -> str:
        # The URL holds the database password, so it is never shown.
        return "_PostgresDialect(<DATABASE_URL>)"

    def connect(self) -> Any:
        return self._psycopg.connect(self._url, autocommit=True, connect_timeout=self._timeout)

    def sql(self, statement: str) -> str:
        # The shared SQL uses ? placeholders and contains no literal ? or %.
        return statement.replace("?", "%s")

    # Every transaction states READ COMMITTED. The locks below are correct only if each
    # statement after the lock sees what was committed before the lock was granted; under
    # REPEATABLE READ (a server or role default some hosts allow) the snapshot would date
    # from the lock request, before the wait, and a charge could miss the one before it.
    BEGIN = "BEGIN ISOLATION LEVEL READ COMMITTED"

    def begin_account_transaction(self, connection: Any, key: str) -> None:
        # A transaction-scoped advisory lock keyed on the email serialises charges to one
        # account without blocking other accounts, and is released by COMMIT or ROLLBACK.
        # SELECT ... FOR UPDATE on the ledger cannot lock rows that do not exist yet, so the
        # advisory lock is the simplest correct choice. A hashtext collision between two
        # emails only makes them queue. Under READ COMMITTED the balance query that follows
        # sees the previous charge. Transaction-scoped locks also work behind PgBouncer.
        connection.execute(self.BEGIN)
        connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))

    def lock(self, connection: Any, key: str) -> None:
        # A second transaction-scoped lock, taken after the account's (see credit_purchase).
        connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))

    def begin_migration(self, connection: Any) -> None:
        # An arbitrary fixed key, so processes starting at once migrate in turn. The second
        # then reads the versions the first recorded and applies nothing twice.
        connection.execute(self.BEGIN)
        connection.execute("SELECT pg_advisory_xact_lock(7311204)")


class AccountStore:
    """Ledger store. A connection is opened per operation, so it is thread-safe.

    ``AccountStore(path)`` keeps the ledger in a SQLite file. Use ``open_store`` to choose
    PostgreSQL when a database URL is configured. Opening a store applies any pending
    migrations. ``DatabaseUnavailable`` is raised whenever the database cannot be reached.
    """

    def __init__(self, path: Path | str | None = None, *, dialect: Any = None) -> None:
        if dialect is None:
            if path is None:
                raise ValueError("AccountStore needs a SQLite path or a dialect.")
            dialect = _SqliteDialect(path)
        self._dialect = dialect
        self._down_until = 0.0
        self.migrate()

    @property
    def backend(self) -> str:
        """Name of the database in use: ``sqlite`` or ``postgresql``."""
        return self._dialect.name

    # -- connections -------------------------------------------------------------------

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        errors = self._dialect.operational_errors
        if time.monotonic() < self._down_until:
            raise DatabaseUnavailable()
        try:
            connection = self._dialect.connect()
        except errors as exc:
            self._down_until = time.monotonic() + RETRY_AFTER_SECONDS
            raise DatabaseUnavailable() from exc
        try:
            yield connection
        except errors as exc:
            raise DatabaseUnavailable() from exc
        finally:
            try:
                connection.close()
            except Exception:  # noqa: BLE001 - closing a broken connection may fail too
                pass

    @contextmanager
    def _transaction(self, key: str) -> Iterator[Any]:
        """A connection inside a transaction serialised on ``key`` (usually the email)."""
        with self._connection() as connection:
            self._dialect.begin_account_transaction(connection, key)
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                try:
                    connection.execute("ROLLBACK")
                except Exception:  # noqa: BLE001 - the original error matters more
                    pass
                raise

    def _execute(self, connection: Any, statement: str, params: tuple = ()) -> Any:
        return connection.execute(self._dialect.sql(statement), params)

    def migrate(self) -> list[int]:
        """Apply pending schema migrations; returns the versions applied."""
        with self._connection() as connection:
            self._dialect.begin_migration(connection)
            try:
                applied = apply_migrations(
                    connection, self._dialect.name, self._dialect.placeholder, _now()
                )
                connection.execute("COMMIT")
            except BaseException:
                try:
                    connection.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    pass
                raise
        return applied

    def schema_version(self) -> int:
        """Highest migration version recorded in the database."""
        with self._connection() as connection:
            row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        return int(row[0] or 0)

    def ping(self) -> None:
        """Raise ``DatabaseUnavailable`` unless the database answers a trivial query."""
        with self._connection() as connection:
            connection.execute("SELECT 1").fetchone()

    def query(self, statement: str, params: tuple = ()) -> list[tuple]:
        """Run a read-only query written with ``?`` placeholders; for reports."""
        with self._connection() as connection:
            return [tuple(row) for row in self._execute(connection, statement, params).fetchall()]

    # -- ledger ------------------------------------------------------------------------

    def balance(self, email: str) -> int:
        """Words the account has left."""
        with self._connection() as connection:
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
        with self._connection() as connection:
            cursor = self._execute(
                connection,
                "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (normalise_email(email), words, reason, ref, _now()),
            )
            return cursor.rowcount == 1

    def ensure_trial(self, email: str, words: int, email_hash: str | None = None) -> bool:
        """Grant the free trial allowance once per person; returns whether it was granted.

        The ledger reference ``trial:<email>`` stops a second trial for a live account. With
        ``email_hash`` (the salted hash analytics uses) the grant is also recorded in
        ``trial_grants``, which account deletion keeps, so an email that has had the trial
        never gets it again. An account from before that table gets its record here too.
        """
        if words <= 0:
            return False
        email = normalise_email(email)
        with self._transaction(email) as connection:
            if email_hash is not None:
                recorded = self._execute(
                    connection,
                    "INSERT INTO trial_grants (email_hash, granted_at) VALUES (?, ?) "
                    "ON CONFLICT DO NOTHING",
                    (email_hash, _now()),
                )
                if recorded.rowcount != 1:
                    return False
            cursor = self._execute(
                connection,
                "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (email, words, "Free trial", f"trial:{email}", _now()),
            )
            return cursor.rowcount == 1

    def charge(self, email: str, words: int, reason: str, ref: str | None = None) -> int:
        """Deduct words and return the new balance. Raises ``InsufficientBalance`` if short.

        The balance is read and the charge written under the account's lock, so two charges
        at once cannot both spend the same words. ``ref``, if given, must be unique.
        """
        if words <= 0:
            return self.balance(email)
        email = normalise_email(email)
        with self._transaction(email) as connection:
            available = int(
                self._execute(
                    connection,
                    "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?",
                    (email,),
                ).fetchone()[0]
            )
            if available < words:
                raise InsufficientBalance(words, available)
            self._execute(
                connection,
                "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (email, -words, reason, ref, _now()),
            )
        return available - words

    def reserve(self, email: str, words: int, reason: str) -> Reservation:
        """Hold ``words`` for a rewrite before anything is sent.

        This is a charge under the account's lock, with a fresh reference, so it raises
        ``InsufficientBalance`` when another tab has already reserved the words. Return what
        is not used with ``release``.
        """
        if words <= 0:
            raise ValueError("A reservation must be a positive number of words.")
        reservation_id = uuid.uuid4().hex
        balance = self.charge(email, words, reason, ref=f"reserve:{reservation_id}")
        return Reservation(id=reservation_id, words=words, balance=balance)

    def release(self, email: str, reservation_id: str, words: int, reason: str) -> int:
        """Return ``words`` of a reservation to the account, once; returns the new balance.

        The credit's reference is ``release:<id>``, so a repeat adds nothing. Raises
        ``ValueError`` if the reservation does not belong to the account or ``words`` is more
        than it holds.
        """
        email = normalise_email(email)
        with self._transaction(email) as connection:
            row = self._execute(
                connection,
                "SELECT delta FROM ledger WHERE ref = ? AND email = ?",
                (f"reserve:{reservation_id}", email),
            ).fetchone()
            if row is None or not 0 <= words <= -int(row[0]):
                raise ValueError("No such reservation, or not a number of words it holds.")
            if words > 0:
                self._execute(
                    connection,
                    "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (email, words, reason, f"release:{reservation_id}", _now()),
                )
            balance = self._execute(
                connection,
                "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?",
                (email,),
            ).fetchone()[0]
        return int(balance)

    def history(self, email: str, limit: int = 20) -> list[LedgerEntry]:
        """Most recent ledger entries, newest first."""
        with self._connection() as connection:
            rows = self._execute(
                connection,
                "SELECT delta, reason, created_at FROM ledger WHERE email = ? "
                "ORDER BY id DESC LIMIT ?",
                (normalise_email(email), limit),
            ).fetchall()
        return [LedgerEntry(delta=row[0], reason=row[1], created_at=row[2]) for row in rows]

    # -- accounts ----------------------------------------------------------------------

    def touch_account(self, email: str) -> bool:
        """Record that the account was seen now; returns whether it is new."""
        email = normalise_email(email)
        now = _now()
        with self._connection() as connection:
            cursor = self._execute(
                connection,
                "INSERT INTO accounts (email, created_at, last_seen_at) VALUES (?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (email, now, now),
            )
            if cursor.rowcount == 1:
                return True
            self._execute(
                connection,
                "UPDATE accounts SET last_seen_at = ? WHERE email = ? AND last_seen_at < ?",
                (now, email, now),
            )
        return False

    def delete_account(self, email: str, email_hash: str) -> None:
        """Delete everything held about the account except its purchase records.

        The ledger, pending checkouts, usage, analytics events and finding feedback go. The
        purchase records are kept for accounting, with the email replaced by
        ``deleted:<email_hash>``. ``email_hash`` is the salted hash analytics uses. If the
        account had the free trial, its ``trial_grants`` record is kept (and made, for an
        account from before that table), so signing in again gives no second trial.
        """
        email = normalise_email(email)
        with self._transaction(email) as connection:
            had_trial = self._execute(
                connection, "SELECT 1 FROM ledger WHERE ref = ?", (f"trial:{email}",)
            ).fetchone()
            if had_trial:
                self._execute(
                    connection,
                    "INSERT INTO trial_grants (email_hash, granted_at) VALUES (?, ?) "
                    "ON CONFLICT DO NOTHING",
                    (email_hash, _now()),
                )
            for statement in (
                "DELETE FROM ledger WHERE email = ?",
                "DELETE FROM pending_checkouts WHERE email = ?",
                "DELETE FROM usage WHERE email = ?",
                "DELETE FROM accounts WHERE email = ?",
            ):
                self._execute(connection, statement, (email,))
            for statement in (
                "DELETE FROM events WHERE user_hash = ?",
                "DELETE FROM finding_feedback WHERE user_hash = ?",
            ):
                self._execute(connection, statement, (email_hash,))
            self._execute(
                connection,
                "UPDATE purchases SET email = ?, updated_at = ? WHERE email = ?",
                (f"{DELETED_PREFIX}{email_hash}", _now(), email),
            )

    # -- checkouts and purchases -------------------------------------------------------

    def add_pending_checkout(self, session_id: str, email: str, plan_id: str) -> None:
        """Remember a checkout that has been started but not yet settled."""
        with self._connection() as connection:
            self._execute(
                connection,
                "INSERT INTO pending_checkouts (session_id, email, plan_id, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (session_id, normalise_email(email), plan_id, _now()),
            )

    def record_checkout_started(
        self, session_id: str, email: str, plan_id: str, words: int
    ) -> None:
        """Record a new checkout as pending and as an open purchase, in one transaction."""
        email = normalise_email(email)
        now = _now()
        with self._transaction(email) as connection:
            self._execute(
                connection,
                "INSERT INTO pending_checkouts (session_id, email, plan_id, created_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (session_id, email, plan_id, now),
            )
            self._execute(
                connection,
                "INSERT INTO purchases (stripe_session_id, email, plan_id, words, status, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, 'open', ?, ?) "
                "ON CONFLICT DO NOTHING",
                (session_id, email, plan_id, words, now, now),
            )

    def pending_checkouts(self, email: str) -> list[str]:
        """Checkout session ids started by the account and not yet settled."""
        with self._connection() as connection:
            rows = self._execute(
                connection,
                "SELECT session_id FROM pending_checkouts WHERE email = ? "
                "ORDER BY created_at, session_id",
                (normalise_email(email),),
            ).fetchall()
        return [row[0] for row in rows]

    def remove_pending_checkout(self, session_id: str) -> None:
        """Forget a checkout that has been settled or has expired."""
        with self._connection() as connection:
            self._execute(
                connection, "DELETE FROM pending_checkouts WHERE session_id = ?", (session_id,)
            )

    def purchase(self, session_id: str) -> PurchaseRecord | None:
        """The purchase record for a Checkout Session, if there is one."""
        with self._connection() as connection:
            row = self._execute(
                connection,
                "SELECT stripe_session_id, email, plan_id, words, status, amount_total, "
                "currency, created_at, credited_at, payment_intent, refunded_amount, "
                "refunded_words FROM purchases WHERE stripe_session_id = ?",
                (session_id,),
            ).fetchone()
        return PurchaseRecord(*row) if row else None

    def is_credited(self, session_id: str) -> bool:
        """Whether the ledger already holds the credit for a Checkout Session."""
        with self._connection() as connection:
            row = self._execute(
                connection, "SELECT 1 FROM ledger WHERE ref = ?", (f"stripe:{session_id}",)
            ).fetchone()
        return row is not None

    def credit_purchase(
        self,
        session_id: str,
        email: str,
        plan_id: str,
        words: int,
        reason: str,
        amount_total: int | None = None,
        currency: str | None = None,
        payment_intent: str | None = None,
    ) -> bool:
        """Credit a paid checkout once and mark its purchase credited, in one transaction.

        Returns whether the credit is new. The ledger's UNIQUE ref ``stripe:<session id>``
        makes a second credit impossible, whichever path (return, webhook, reconciliation,
        older code) got there first. ``payment_intent`` is kept so that a refund of the
        payment can be matched to the purchase.

        A refund of ``payment_intent`` that arrived before this credit (see ``record_refund``)
        is applied in the same transaction: the words it covers are removed at once and the
        purchase records the refund. A payment refunded first is therefore never left
        credited, whichever path credits it later (ACC-4).
        """
        if words <= 0:
            raise ValueError("A credit must be a positive number of words.")
        email = normalise_email(email)
        currency = currency.lower() if currency else None
        now = _now()
        with self._transaction(email) as connection:
            early = None
            if payment_intent:
                # Taken after the account's lock. record_refund takes only this one, so the
                # two never wait on each other, and whichever commits first is seen.
                self._dialect.lock(connection, _payment_lock(payment_intent))
                early = self._execute(
                    connection,
                    "SELECT charge_id, amount, amount_refunded, fully_refunded "
                    "FROM refunds_before_credit WHERE payment_intent = ? AND applied_at IS NULL",
                    (payment_intent,),
                ).fetchone()
            cursor = self._execute(
                connection,
                "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (email, words, reason, f"stripe:{session_id}", now),
            )
            added = cursor.rowcount == 1
            self._execute(
                connection,
                "INSERT INTO purchases (stripe_session_id, email, plan_id, words, amount_total, "
                "currency, payment_intent, status, created_at, updated_at, credited_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'credited', ?, ?, ?) "
                "ON CONFLICT (stripe_session_id) DO UPDATE SET status = 'credited', "
                "credited_at = COALESCE(purchases.credited_at, excluded.credited_at), "
                "amount_total = COALESCE(excluded.amount_total, purchases.amount_total), "
                "currency = COALESCE(excluded.currency, purchases.currency), "
                "payment_intent = COALESCE(purchases.payment_intent, excluded.payment_intent), "
                "updated_at = excluded.updated_at",
                (session_id, email, plan_id, words, amount_total, currency, payment_intent,
                 now, now, now),
            )
            if added and early is not None:
                charge_id, amount, amount_refunded = early[0], int(early[1]), int(early[2])
                target = _refunded_words(words, amount, amount_refunded, bool(early[3]))
                self._remove_refunded_words(
                    connection, email, target, f"refund:{charge_id}:{amount_refunded}", now
                )
                self._execute(
                    connection,
                    "UPDATE purchases SET refunded_amount = ?, refunded_words = ?, "
                    "refunded_at = ?, updated_at = ? WHERE stripe_session_id = ?",
                    (amount_refunded, target, now, now, session_id),
                )
                self._execute(
                    connection,
                    "UPDATE refunds_before_credit SET stripe_session_id = ?, applied_at = ?, "
                    "updated_at = ? WHERE payment_intent = ?",
                    (session_id, now, now, payment_intent),
                )
            self._execute(
                connection, "DELETE FROM pending_checkouts WHERE session_id = ?", (session_id,)
            )
        return added

    def refunded_before_credit(self, payment_intent: str) -> bool:
        """Whether a refund of this payment arrived before any credit and awaits it."""
        if not payment_intent:
            return False
        with self._connection() as connection:
            row = self._execute(
                connection,
                "SELECT 1 FROM refunds_before_credit "
                "WHERE payment_intent = ? AND applied_at IS NULL",
                (payment_intent,),
            ).fetchone()
        return row is not None

    def _remove_refunded_words(
        self, connection: Any, email: str, words: int, ref: str, now: str
    ) -> int:
        """Remove up to ``words`` unspent words for a refund; returns how many were removed.

        Words already spent are not taken back, so the balance never goes below zero. A
        deleted account has no ledger left, so nothing is removed.
        """
        if words <= 0 or email.startswith(DELETED_PREFIX):
            return 0
        balance = int(
            self._execute(
                connection,
                "SELECT COALESCE(SUM(delta), 0) FROM ledger WHERE email = ?",
                (email,),
            ).fetchone()[0]
        )
        removed = min(words, max(balance, 0))
        if removed > 0:
            self._execute(
                connection,
                "INSERT INTO ledger (email, delta, reason, ref, created_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (email, -removed, f"Refund: {removed:,} unused words removed", ref, now),
            )
        return removed

    def _hold_refund_before_credit(
        self,
        payment_intent: str,
        charge_id: str,
        amount: int,
        amount_refunded: int,
        fully_refunded: bool,
    ) -> tuple[str, str] | None:
        """Keep a refund that matches no credited purchase, for the credit to apply.

        Runs under the payment's lock, which ``credit_purchase`` also takes, so a credit and
        a refund that arrive together cannot both miss each other. Returns the purchase's
        ``(session id, email)`` if a credit was committed meanwhile, else ``None``. A repeated
        or smaller (older) notice changes nothing.
        """
        now = _now()
        with self._transaction(_payment_lock(payment_intent)) as connection:
            row = self._execute(
                connection,
                "SELECT stripe_session_id, email FROM purchases "
                "WHERE payment_intent = ? AND status = 'credited'",
                (payment_intent,),
            ).fetchone()
            if row is not None:
                return row[0], row[1]
            held = self._execute(
                connection,
                "SELECT amount_refunded, fully_refunded FROM refunds_before_credit "
                "WHERE payment_intent = ?",
                (payment_intent,),
            ).fetchone()
            values = (charge_id, max(amount, 0), max(amount_refunded, 0), int(fully_refunded))
            if held is None:
                self._execute(
                    connection,
                    "INSERT INTO refunds_before_credit (charge_id, amount, amount_refunded, "
                    "fully_refunded, payment_intent, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (*values, payment_intent, now, now),
                )
            elif amount_refunded > int(held[0]) or (fully_refunded and not held[1]):
                self._execute(
                    connection,
                    "UPDATE refunds_before_credit SET charge_id = ?, amount = ?, "
                    "amount_refunded = ?, fully_refunded = ?, updated_at = ? "
                    "WHERE payment_intent = ? AND applied_at IS NULL",
                    (*values, now, payment_intent),
                )
        return None

    def set_purchase_status(
        self,
        session_id: str,
        status: str,
        *,
        email: str | None = None,
        plan_id: str | None = None,
        words: int | None = None,
        amount_total: int | None = None,
        currency: str | None = None,
    ) -> str | None:
        """Move a purchase to ``open``, ``processing``, ``failed`` or ``expired``.

        A purchase never moves back (see ``PURCHASE_RANK``), so a late event cannot undo a
        credit. A failed or expired checkout is also dropped from the pending list. A purchase
        with no record is created when its email, plan and words are known. Returns the
        status the purchase ends with, or ``None`` if there is no record.
        """
        if status not in PURCHASE_RANK or status == "credited":
            raise ValueError(f"Unsupported purchase status: {status}")
        lower = [name for name, rank in PURCHASE_RANK.items() if rank < PURCHASE_RANK[status]]
        currency = currency.lower() if currency else None
        now = _now()
        key = normalise_email(email) if email else session_id
        with self._transaction(key) as connection:
            if lower:
                marks = ", ".join("?" for _ in lower)
                # The status condition sits in the UPDATE itself, so under PostgreSQL's READ
                # COMMITTED a concurrent credit that commits first is seen and kept.
                self._execute(
                    connection,
                    "UPDATE purchases SET status = ?, updated_at = ?, "
                    "amount_total = COALESCE(?, amount_total), currency = COALESCE(?, currency) "
                    f"WHERE stripe_session_id = ? AND status IN ({marks})",
                    (status, now, amount_total, currency, session_id, *lower),
                )
            row = self._execute(
                connection,
                "SELECT status FROM purchases WHERE stripe_session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None and email and plan_id and words and words > 0:
                self._execute(
                    connection,
                    "INSERT INTO purchases (stripe_session_id, email, plan_id, words, "
                    "amount_total, currency, status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (session_id, normalise_email(email), plan_id, words, amount_total,
                     currency, status, now, now),
                )
                row = (status,)
            if status in {"failed", "expired"}:
                self._execute(
                    connection, "DELETE FROM pending_checkouts WHERE session_id = ?", (session_id,)
                )
        return row[0] if row else None

    def record_refund(
        self,
        payment_intent: str,
        charge_id: str,
        amount: int,
        amount_refunded: int,
        fully_refunded: bool,
    ) -> RefundRecord | None:
        """Record a refund of the purchase paid by ``payment_intent`` and remove its words.

        ``amount_refunded`` is the charge's total refunded so far, so repeated and partial
        refunds are handled alike: the words covered are the pack's words in proportion to
        the amount refunded (all of them for a full refund), and only the increase since the
        last recorded refund is removed. Words already spent are not taken back, so the
        balance never goes below zero. A repeated or out-of-order notice removes nothing.

        Returns ``None`` if no credited purchase has this payment. The refund is then kept in
        ``refunds_before_credit``, and ``credit_purchase`` applies it if the payment is
        credited later (ACC-4).
        """
        with self._connection() as connection:
            row = self._execute(
                connection,
                "SELECT stripe_session_id, email FROM purchases "
                "WHERE payment_intent = ? AND status = 'credited'",
                (payment_intent,),
            ).fetchone()
        if row is None:
            row = self._hold_refund_before_credit(
                payment_intent, charge_id, amount, amount_refunded, fully_refunded
            )
            if row is None:
                return None
        session_id, email = row[0], row[1]
        now = _now()
        with self._transaction(email) as connection:
            words, covered = self._execute(
                connection,
                "SELECT words, COALESCE(refunded_words, 0) FROM purchases "
                "WHERE stripe_session_id = ?",
                (session_id,),
            ).fetchone()
            words, covered = int(words), int(covered)
            target = _refunded_words(words, amount, amount_refunded, fully_refunded)
            if target <= covered:
                return RefundRecord(session_id, 0, covered, new=False)

            removed = self._remove_refunded_words(
                connection, email, target - covered, f"refund:{charge_id}:{amount_refunded}", now
            )
            self._execute(
                connection,
                "UPDATE purchases SET refunded_amount = ?, refunded_words = ?, "
                "refunded_at = ?, updated_at = ? WHERE stripe_session_id = ?",
                (max(amount_refunded, 0), target, now, now, session_id),
            )
        return RefundRecord(session_id, removed, target, new=True)

    # -- usage and analytics -----------------------------------------------------------

    def record_usage(
        self,
        email: str,
        words_charged: int,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_micro_usd: int,
    ) -> None:
        """Record what one rewrite cost."""
        with self._connection() as connection:
            self._execute(
                connection,
                "INSERT INTO usage (email, words_charged, model, input_tokens, output_tokens, "
                "cost_micro_usd, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (normalise_email(email), words_charged, model, input_tokens, output_tokens,
                 cost_micro_usd, _now()),
            )

    def uncharged_rewrites(self, email: str, within_seconds: int = 3600) -> int:
        """Rewrites recorded in the last ``within_seconds`` that charged the account nothing.

        Each rewrite request that reached the AI service has one usage row; a row with no words
        charged is one whose paragraphs all failed, were rejected or came back unchanged.
        """
        since = datetime.fromtimestamp(time.time() - within_seconds, timezone.utc)
        with self._connection() as connection:
            row = self._execute(
                connection,
                "SELECT COUNT(*) FROM usage "
                "WHERE email = ? AND words_charged = 0 AND created_at >= ?",
                (normalise_email(email), since.strftime("%Y-%m-%d %H:%M:%S")),
            ).fetchone()
        return int(row[0])

    def insert_event(
        self, event: str, user_hash: str | None, session_id: str | None, props: str,
        created_at: str | None = None,
    ) -> None:
        """Store one analytics event; the caller has already cleaned it."""
        with self._connection() as connection:
            self._execute(
                connection,
                "INSERT INTO events (event, user_hash, session_id, props, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (event, user_hash, session_id, props, created_at or _now()),
            )

    def insert_feedback(
        self,
        finding_key: str,
        category: str,
        severity: str,
        useful: bool,
        user_hash: str | None,
        session_id: str | None,
        created_at: str | None = None,
    ) -> None:
        """Store one useful or not-useful vote on a finding."""
        with self._connection() as connection:
            self._execute(
                connection,
                "INSERT INTO finding_feedback (finding_key, category, severity, useful, "
                "user_hash, session_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (finding_key, category, severity, int(bool(useful)), user_hash, session_id,
                 created_at or _now()),
            )


def _dialect_for(database_url: str | None, sqlite_path: Path | str, connect_timeout: int) -> Any:
    url = (database_url or "").strip()
    if not url:
        return _SqliteDialect(sqlite_path)
    if not url.lower().startswith(_POSTGRES_SCHEMES):
        raise ValueError(
            "DATABASE_URL must be a PostgreSQL URL starting with postgresql:// "
            "(or postgres://). Leave it blank to use the local SQLite ledger."
        )
    return _PostgresDialect(url, connect_timeout=connect_timeout)


def read_schema_version(
    database_url: str | None,
    sqlite_path: Path | str,
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT,
) -> int:
    """The database's schema version without changing anything; 0 if it has none yet."""
    if not (database_url or "").strip() and not Path(sqlite_path).exists():
        return 0
    dialect = _dialect_for(database_url, sqlite_path, connect_timeout)
    try:
        connection = dialect.connect()
    except dialect.operational_errors as exc:
        raise DatabaseUnavailable() from exc
    try:
        if dialect.name == "sqlite":
            check = (
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'schema_migrations'"
            )
        else:
            check = "SELECT 1 WHERE to_regclass('schema_migrations') IS NOT NULL"
        if connection.execute(check).fetchone() is None:
            return 0
        row = connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
        return int(row[0] or 0) if row else 0
    except dialect.operational_errors as exc:
        raise DatabaseUnavailable() from exc
    finally:
        connection.close()


_open_failures: dict[str, float] = {}
_open_lock = threading.Lock()


def open_store(
    database_url: str | None,
    sqlite_path: Path | str,
    connect_timeout: int = DEFAULT_CONNECT_TIMEOUT,
) -> AccountStore:
    """Open the ledger in PostgreSQL if ``database_url`` is set, otherwise in SQLite.

    Pending migrations are applied. The URL is never included in an error message, because
    it holds the password. ``DatabaseUnavailable`` is raised if the database cannot be
    reached, and raised again at once for ``RETRY_AFTER_SECONDS`` after a failure.
    """
    url = (database_url or "").strip()
    dialect = _dialect_for(url, sqlite_path, connect_timeout)
    if not url:
        return AccountStore(dialect=dialect)
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    with _open_lock:
        if time.monotonic() < _open_failures.get(key, 0.0):
            raise DatabaseUnavailable()
    try:
        return AccountStore(dialect=dialect)
    except DatabaseUnavailable:
        with _open_lock:
            _open_failures[key] = time.monotonic() + RETRY_AFTER_SECONDS
        raise
