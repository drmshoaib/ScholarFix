"""The PostgreSQL code paths of the store, run through a stand-in for psycopg.

No server is needed. The fake ``psycopg`` module checks each statement as psycopg would
receive it (``%s`` placeholders, one per parameter, no ``?`` or stray ``%``, no Python bool
for an INTEGER column), checks that every transaction states READ COMMITTED and takes its
advisory lock before anything else, and then runs the statement on SQLite. Sums come back as
``Decimal``, as PostgreSQL returns SUM of a BIGINT column.

What only a real server can show (advisory locks between connections, rowcount after
ON CONFLICT, psycopg's type adaptation, the DDL itself) is covered by the PostgreSQL cases
in test_accounts_and_billing.py, which CI runs against PostgreSQL 16
(.github/workflows/tests.yml).
"""

from __future__ import annotations

import re
import sqlite3
import sys
import types
from decimal import Decimal
from pathlib import Path

import pytest

from accounts.migrations import LATEST_VERSION, MIGRATIONS
from accounts.store import InsufficientBalance, open_store, read_schema_version
from admin.metrics import collect_metrics
from tests.postgres_support import POSTGRES_TABLES

URL = "postgresql://scholarfix:pw@db.invalid/scholarfix"
BEGIN = "BEGIN ISOLATION LEVEL READ COMMITTED"
EMAIL = "ada@example.com"


class FakeCursor:
    def __init__(self, cursor: sqlite3.Cursor, sums: bool) -> None:
        self._cursor = cursor
        self._sums = sums
        self.rowcount = cursor.rowcount

    def _row(self, row):
        if row is None or not self._sums:
            return row
        return tuple(Decimal(value) if type(value) is int else value for value in row)

    def fetchone(self):
        return self._row(self._cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self._cursor.fetchall()]


class FakeConnection:
    """One psycopg connection in autocommit mode, backed by a SQLite file."""

    def __init__(self, path: Path, log: list[tuple[str, tuple]]) -> None:
        self._db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._log = log
        self._in_transaction = False
        self._locked = False

    def execute(self, query: str, params=None) -> FakeCursor:
        params = tuple(params or ())
        self._log.append((query, params))
        assert "?" not in query, f"psycopg does not understand ? placeholders: {query}"
        assert query.count("%s") == len(params), f"placeholders and parameters differ: {query}"
        assert "%" not in query.replace("%s", ""), f"a literal % needs escaping: {query}"
        for value in params:
            assert value is None or type(value) in (str, int, float), (query, value)
        words = " ".join(query.split()).upper()

        if words.startswith("BEGIN"):
            assert words == BEGIN, f"a transaction must state its isolation level: {query}"
            assert not self._in_transaction
            self._in_transaction, self._locked = True, False
            return FakeCursor(self._db.execute("BEGIN IMMEDIATE"), False)
        if words in ("COMMIT", "ROLLBACK"):
            assert self._in_transaction
            self._in_transaction = False
            return FakeCursor(self._db.execute(words), False)
        if "PG_ADVISORY_XACT_LOCK" in words:
            assert self._in_transaction, "a transaction-scoped lock outside a transaction"
            self._locked = True
            return FakeCursor(self._db.execute("SELECT NULL"), False)
        if self._in_transaction:
            assert self._locked, f"a statement ran before the advisory lock: {query}"

        statement = (
            query.replace("BIGINT GENERATED ALWAYS AS IDENTITY", "INTEGER")
            .replace("to_regclass('schema_migrations') IS NOT NULL",
                     "EXISTS (SELECT 1 FROM sqlite_master WHERE name = 'schema_migrations')")
            .replace("%s", "?")
        )
        return FakeCursor(self._db.execute(statement, params), "SUM(" in words)

    def close(self) -> None:
        self._db.close()


@pytest.fixture
def log(monkeypatch, tmp_path: Path) -> list[tuple[str, tuple]]:
    """Install the fake psycopg; returns the log of every statement sent to it."""
    statements: list[tuple[str, tuple]] = []
    module = types.ModuleType("psycopg")
    module.OperationalError = sqlite3.OperationalError
    module.InterfaceError = sqlite3.InterfaceError

    def connect(conninfo: str, *, autocommit: bool = False, connect_timeout=None, **_kw):
        assert conninfo == URL
        assert autocommit is True, "the store manages its own transactions"
        assert connect_timeout and connect_timeout >= 1
        return FakeConnection(tmp_path / "postgres.db", statements)

    module.connect = connect
    monkeypatch.setitem(sys.modules, "psycopg", module)
    return statements


def open_postgres(tmp_path: Path):
    return open_store(URL, tmp_path / "unused.db")


def transactions(log: list[tuple[str, tuple]]) -> list[list[tuple[str, tuple]]]:
    """The statements of each transaction in the log, BEGIN to COMMIT or ROLLBACK."""
    found, current = [], None
    for query, params in log:
        words = " ".join(query.split()).upper()
        if words.startswith("BEGIN"):
            current = []
        if current is not None:
            current.append((words, params))
        if words in ("COMMIT", "ROLLBACK"):
            found.append(current)
            current = None
    return found


def test_migrations_run_once_on_postgres(log, tmp_path: Path) -> None:
    store = open_postgres(tmp_path)
    again = open_postgres(tmp_path)

    assert store.backend == "postgresql"
    assert store.schema_version() == LATEST_VERSION
    assert again.migrate() == []
    assert read_schema_version(URL, tmp_path / "unused.db") == LATEST_VERSION
    migrations = [t for t in transactions(log) if "7311204" in t[1][0]]
    assert len(migrations) == 3
    assert all(t[0][0] == BEGIN and t[-1][0] == "COMMIT" for t in migrations)


def test_the_postgres_schema_uses_identity_and_bigint() -> None:
    statements = [s for m in MIGRATIONS for s in m.for_dialect("postgresql")]
    text = "\n".join(statements)

    assert "AUTOINCREMENT" not in text and "{id}" not in text and "{bigint}" not in text
    ids = sum(statement.count("{id}") for m in MIGRATIONS for statement in m.statements)
    assert ids and text.count("id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY") == ids
    for column in ("amount_total", "cost_micro_usd", "refunded_amount", "amount_refunded"):
        assert re.search(rf"\b{column} BIGINT\b", text), column
    for statement in statements:
        first = " ".join(statement.split()).upper()
        assert first.startswith(("CREATE TABLE IF NOT EXISTS", "CREATE INDEX IF NOT EXISTS",
                                 "CREATE UNIQUE INDEX IF NOT EXISTS", "ALTER TABLE")), first


def test_every_table_is_emptied_between_postgres_tests() -> None:
    created = {
        match.group(1)
        for migration in MIGRATIONS
        for statement in migration.for_dialect("postgresql")
        if (match := re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", statement))
    }
    assert created == set(POSTGRES_TABLES)


def test_the_store_speaks_postgres(log, tmp_path: Path) -> None:
    """Every store operation, as PostgreSQL would receive it, gives the SQLite results."""
    store = open_postgres(tmp_path)

    assert store.touch_account(EMAIL) is True and store.touch_account(EMAIL) is False
    assert store.ensure_trial(EMAIL, 1_000, email_hash="h1") is True
    assert store.ensure_trial(EMAIL, 1_000, email_hash="h1") is False
    assert store.add_words(EMAIL, 500, "Top-up", ref="manual:1") is True
    assert store.add_words(EMAIL, 500, "Top-up", ref="manual:1") is False
    assert store.charge(EMAIL, 200, "Rewrite") == 1_300
    with pytest.raises(InsufficientBalance):
        store.charge(EMAIL, 5_000, "Rewrite")
    held = store.reserve(EMAIL, 300, "Rewrite")
    assert store.release(EMAIL, held.id, 100, "Unused") == 1_100
    assert store.release(EMAIL, held.id, 100, "Unused") == 1_100
    assert store.history(EMAIL, limit=1)[0].delta == 100

    store.record_checkout_started("cs_1", EMAIL, "pack", 10_000)
    assert store.pending_checkouts(EMAIL) == ["cs_1"]
    assert store.set_purchase_status("cs_1", "processing") == "processing"
    assert store.credit_purchase("cs_1", EMAIL, "pack", 10_000, "Purchase", 900, "GBP",
                                 payment_intent="pi_1") is True
    assert store.credit_purchase("cs_1", EMAIL, "pack", 10_000, "Purchase",
                                 payment_intent="pi_1") is False
    assert store.set_purchase_status("cs_1", "expired") == "credited"
    assert store.is_credited("cs_1") and store.pending_checkouts(EMAIL) == []
    assert store.record_refund("pi_1", "ch_1", 900, 450, False).words_removed == 5_000
    assert store.balance(EMAIL) == 6_100

    assert store.record_refund("pi_2", "ch_2", 900, 900, True) is None
    assert store.refunded_before_credit("pi_2")
    assert store.credit_purchase("cs_2", EMAIL, "pack", 10_000, "Purchase", 900, "gbp",
                                 payment_intent="pi_2") is True
    assert store.balance(EMAIL) == 6_100

    store.record_usage(EMAIL, 0, "model", 10, 0, 5)
    store.record_usage(EMAIL, 200, "model", 10, 20, 7)
    assert store.uncharged_rewrites(EMAIL) == 1
    store.insert_event("upload", "h1", "s1", '{"file_type": "pdf"}')
    store.insert_feedback("k1", "grammar", "low", True, "h1", "s1")
    metrics = collect_metrics(store)
    assert metrics.revenue["GBP"][1] == 2
    assert (metrics.rewrite_requests, metrics.rewrite_words) == (2, 200)
    assert [(row.category, row.useful) for row in metrics.feedback] == [("grammar", 1)]

    store.delete_account(EMAIL, "h1")
    assert store.balance(EMAIL) == 0
    assert store.purchase("cs_1").email == "deleted:h1"
    assert store.query("SELECT COUNT(*) FROM events") == [(0,)]


def test_every_transaction_takes_its_locks_first(log, tmp_path: Path) -> None:
    store = open_postgres(tmp_path)
    log.clear()

    store.charge(EMAIL, 0, "Nothing")
    store.add_words(EMAIL, 100, "Top-up")
    store.charge(EMAIL, 10, "Rewrite")
    store.record_refund("pi_9", "ch_9", 900, 900, True)
    store.credit_purchase("cs_9", EMAIL, "pack", 1_000, "Purchase", 900, "gbp",
                          payment_intent="pi_9")

    found = transactions(log)
    assert [t[0][0] for t in found] == [BEGIN] * 3
    locks = [[params for words, params in t if "PG_ADVISORY_XACT_LOCK" in words] for t in found]
    # A charge locks the account; an early refund its payment; the credit both, in that order.
    assert locks == [[(EMAIL,)], [("payment:pi_9",)], [(EMAIL,), ("payment:pi_9",)]]
    assert all(t[1][0].startswith("SELECT PG_ADVISORY_XACT_LOCK") for t in found)
    assert store.balance(EMAIL) == 90
