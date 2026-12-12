"""Schema migrations, purchase records, account deletion and database outages."""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import accounts.store as store_module
from accounts.identity import email_from_identity, hash_identity
from accounts.migrations import LATEST_VERSION, MIGRATIONS, Migration
from accounts.store import (
    AccountStore,
    DatabaseUnavailable,
    open_store,
    read_schema_version,
)

# The schema exactly as the app created it before migrations were introduced.
LEGACY_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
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
NEW_TABLES = {"accounts", "purchases", "usage", "events", "finding_feedback", "trial_grants"}


def tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {row[0] for row in rows}


def test_fresh_database_gets_every_table_at_the_latest_version(tmp_path: Path) -> None:
    store = open_store(None, tmp_path / "fresh.db")

    assert {"ledger", "pending_checkouts", "schema_migrations"} | NEW_TABLES <= tables(
        tmp_path / "fresh.db"
    )
    assert store.schema_version() == LATEST_VERSION
    assert store.migrate() == []  # nothing left to apply


def test_existing_ledger_is_adopted_and_its_data_kept(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as connection:
        for statement in LEGACY_SCHEMA:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO ledger (email, delta, reason, ref, created_at) "
            "VALUES ('ada@example.com', 1000, 'Free trial', 'trial:ada@example.com', '2026-01-01')"
        )
        connection.execute(
            "INSERT INTO pending_checkouts VALUES ('cs_old', 'ada@example.com', 'p', '2026-01-01')"
        )
    assert read_schema_version(None, path) == 0

    store = open_store(None, path)

    assert store.schema_version() == LATEST_VERSION
    assert store.balance("ada@example.com") == 1000
    assert store.pending_checkouts("ada@example.com") == ["cs_old"]
    assert store.ensure_trial("ada@example.com", 1000) is False


def test_older_code_still_works_against_a_migrated_database(tmp_path: Path) -> None:
    path = tmp_path / "rollback.db"
    open_store(None, path).add_words("ada@example.com", 50, "Top-up")

    # What the previous release does on start-up and when crediting a payment.
    with sqlite3.connect(path) as connection:
        for statement in LEGACY_SCHEMA:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO ledger (email, delta, reason, ref, created_at) "
            "VALUES ('ada@example.com', 100, 'Purchase', 'stripe:cs_1', '2026-01-02') "
            "ON CONFLICT DO NOTHING"
        )

    store = open_store(None, path)
    assert store.balance("ada@example.com") == 150
    # The newer code sees the older code's credit and does not repeat it.
    assert store.credit_purchase("cs_1", "ada@example.com", "p", 100, "Purchase") is False
    assert store.balance("ada@example.com") == 150
    assert store.purchase("cs_1").status == "credited"


def test_unknown_later_versions_are_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "newer.db"
    open_store(None, path)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO schema_migrations VALUES (99, 'from a newer release', '2027-01-01')"
        )

    store = open_store(None, path)

    assert store.migrate() == []
    assert store.schema_version() == 99


def test_migrations_are_numbered_in_order_and_written_for_both_dialects() -> None:
    assert [m.version for m in MIGRATIONS] == list(range(1, LATEST_VERSION + 1))
    for migration in MIGRATIONS:
        sqlite_sql = " ".join(migration.for_dialect("sqlite"))
        postgres_sql = " ".join(migration.for_dialect("postgresql"))
        assert "{" not in sqlite_sql.replace("'{}'", "")
        assert "AUTOINCREMENT" not in postgres_sql
        assert "%" not in postgres_sql and "?" not in postgres_sql
    assert "GENERATED ALWAYS AS IDENTITY" in " ".join(MIGRATIONS[1].for_dialect("postgresql"))
    with pytest.raises(ValueError):
        Migration(3, "x", ()).for_dialect("mysql")


def test_check_constraints_reject_bad_rows(tmp_path: Path) -> None:
    path = tmp_path / "checks.db"
    open_store(None, path)
    bad_rows = [
        "INSERT INTO purchases (stripe_session_id, email, plan_id, words, status, created_at, "
        "updated_at) VALUES ('cs', 'a@b.co', 'p', 0, 'open', 't', 't')",
        "INSERT INTO purchases (stripe_session_id, email, plan_id, words, status, created_at, "
        "updated_at) VALUES ('cs', 'a@b.co', 'p', 10, 'refunded', 't', 't')",
        "INSERT INTO purchases (stripe_session_id, email, plan_id, words, status, created_at, "
        "updated_at, credited_at) VALUES ('cs', 'a@b.co', 'p', 10, 'open', 't', 't', 't')",
        "INSERT INTO usage (email, words_charged, model, input_tokens, output_tokens, "
        "cost_micro_usd, created_at) VALUES ('a@b.co', -1, 'm', 0, 0, 0, 't')",
        "INSERT INTO finding_feedback (finding_key, category, severity, useful, created_at) "
        "VALUES ('k', 'clarity', 'high', 2, 't')",
        "INSERT INTO finding_feedback (finding_key, category, severity, useful, created_at) "
        "VALUES ('k', 'clarity', 'urgent', 1, 't')",
    ]
    with sqlite3.connect(path) as connection:
        for statement in bad_rows:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement)


def test_purchase_is_credited_once_and_never_moves_back(tmp_path: Path) -> None:
    store = open_store(None, tmp_path / "p.db")
    store.record_checkout_started("cs_1", "Ada@Example.com", "pack_small", 100)
    assert store.purchase("cs_1").status == "open"
    assert store.pending_checkouts("ada@example.com") == ["cs_1"]

    assert store.set_purchase_status("cs_1", "processing") == "processing"
    assert store.credit_purchase(
        "cs_1", "ada@example.com", "pack_small", 100, "Purchase", 900, "GBP"
    ) is True
    assert store.credit_purchase("cs_1", "ada@example.com", "pack_small", 100, "Purchase") is False
    # A late "processing" or "expired" cannot undo the credit.
    assert store.set_purchase_status("cs_1", "processing") == "credited"
    assert store.set_purchase_status("cs_1", "expired") == "credited"

    record = store.purchase("cs_1")
    assert (record.status, record.amount_total, record.currency) == ("credited", 900, "gbp")
    assert record.credited_at
    assert store.balance("ada@example.com") == 100
    assert store.pending_checkouts("ada@example.com") == []
    with pytest.raises(ValueError):
        store.set_purchase_status("cs_1", "credited")


def test_failed_and_expired_checkouts_leave_the_pending_list(tmp_path: Path) -> None:
    store = open_store(None, tmp_path / "p.db")
    store.record_checkout_started("cs_f", "ada@example.com", "p", 10)
    store.record_checkout_started("cs_e", "ada@example.com", "p", 10)

    assert store.set_purchase_status("cs_f", "failed") == "failed"
    assert store.set_purchase_status("cs_e", "expired") == "expired"
    assert store.set_purchase_status("cs_unknown", "expired") is None

    assert store.pending_checkouts("ada@example.com") == []
    assert store.balance("ada@example.com") == 0


def test_concurrent_purchase_credits_apply_once(tmp_path: Path) -> None:
    path = tmp_path / "race.db"
    open_store(None, path).record_checkout_started("cs_r", "ada@example.com", "p", 500)
    results: list[bool] = []
    start = threading.Barrier(8)

    def credit() -> None:
        store = open_store(None, path)
        start.wait()
        results.append(store.credit_purchase("cs_r", "ada@example.com", "p", 500, "Purchase"))

    threads = [threading.Thread(target=credit) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(True) == 1
    assert open_store(None, path).balance("ada@example.com") == 500


def test_accounts_record_first_and_last_visit(tmp_path: Path) -> None:
    store = open_store(None, tmp_path / "a.db")

    assert store.touch_account("Ada@Example.com") is True
    assert store.touch_account("ada@example.com") is False
    assert store.query("SELECT COUNT(*) FROM accounts") == [(1,)]


def test_delete_account_removes_personal_records_and_keeps_anonymous_purchases(
    tmp_path: Path,
) -> None:
    store = open_store(None, tmp_path / "d.db")
    email, other = "ada@example.com", "bob@example.com"
    salt = "salt-1234567890ab"
    ada_hash, bob_hash = hash_identity(email, salt), hash_identity(other, salt)
    for address, digest in ((email, ada_hash), (other, bob_hash)):
        store.touch_account(address)
        store.ensure_trial(address, 1000)
        store.record_usage(address, 100, "gpt-4o", 200, 150, 1234)
        store.insert_event("rewrite_ok", digest, "s1", "{}")
        store.insert_feedback("k1", "clarity", "low", True, digest, None)
    store.record_checkout_started("cs_open", email, "p", 10)
    store.credit_purchase("cs_paid", email, "p", 10, "Purchase", 900, "gbp")

    store.delete_account(email, ada_hash)

    assert store.balance(email) == 0 and store.history(email) == []
    assert store.pending_checkouts(email) == []
    for table in ("usage", "accounts"):
        assert store.query(f"SELECT COUNT(*) FROM {table} WHERE email = ?", (email,)) == [(0,)]
    for table in ("events", "finding_feedback"):
        assert store.query(f"SELECT COUNT(*) FROM {table} WHERE user_hash = ?", (ada_hash,)) == [
            (0,)
        ]
    paid = store.purchase("cs_paid")
    assert paid.email == f"deleted:{ada_hash}" and paid.status == "credited"
    assert paid.amount_total == 900
    assert store.query("SELECT COUNT(*) FROM purchases WHERE email = ?", (email,)) == [(0,)]
    # The other account is untouched.
    assert store.balance(other) == 1000
    assert store.query("SELECT COUNT(*) FROM events WHERE user_hash = ?", (bob_hash,)) == [(1,)]


class BrokenDialect:
    """A dialect whose database never answers."""

    name = "sqlite"
    placeholder = "?"
    operational_errors = (sqlite3.OperationalError,)

    def __init__(self) -> None:
        self.attempts = 0

    def connect(self):
        self.attempts += 1
        raise sqlite3.OperationalError("connection refused by host db.internal")


def test_unreachable_database_raises_a_safe_error_and_backs_off() -> None:
    dialect = BrokenDialect()

    with pytest.raises(DatabaseUnavailable) as raised:
        AccountStore(dialect=dialect)
    assert "db.internal" not in str(raised.value)
    assert dialect.attempts == 1


def test_store_stops_retrying_for_a_while_after_a_failure(tmp_path: Path, monkeypatch) -> None:
    store = open_store(None, tmp_path / "ok.db")
    real_connect = store._dialect.connect
    calls = {"n": 0}

    def failing_connect():
        calls["n"] += 1
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(store._dialect, "connect", failing_connect)
    with pytest.raises(DatabaseUnavailable):
        store.balance("ada@example.com")
    with pytest.raises(DatabaseUnavailable):
        store.balance("ada@example.com")
    assert calls["n"] == 1  # the second call failed at once

    monkeypatch.setattr(store._dialect, "connect", real_connect)
    monkeypatch.setattr(store, "_down_until", time.monotonic() - 1)
    assert store.balance("ada@example.com") == 0


def test_unreachable_postgres_is_reported_without_the_url(monkeypatch, tmp_path: Path) -> None:
    class OperationalError(Exception):
        pass

    attempts = []

    def connect(url, **kwargs):
        attempts.append(kwargs)
        raise OperationalError("could not connect to server: s3cret@db.example")

    fake = SimpleNamespace(
        connect=connect, OperationalError=OperationalError, InterfaceError=OperationalError
    )
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    monkeypatch.setattr(store_module, "_open_failures", {})
    url = "postgresql://user:s3cret@db.example/ledger"

    with pytest.raises(DatabaseUnavailable) as raised:
        open_store(url, tmp_path / "unused.db", connect_timeout=3)
    assert "s3cret" not in str(raised.value)
    assert attempts == [{"autocommit": True, "connect_timeout": 3}]
    with pytest.raises(DatabaseUnavailable):
        open_store(url, tmp_path / "unused.db")
    assert len(attempts) == 1  # backed off without trying again


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        ({"email": " Ada@Example.com ", "email_verified": True}, "ada@example.com"),
        ({"email": "ada@example.com"}, "ada@example.com"),
        ({"email": "ada@example.com", "email_verified": False}, None),
        ({"email": "ada@example.com", "email_verified": "false"}, None),
        ({"email": ""}, None),
        ({"email": "not-an-address"}, None),
        ({"email": "ada@localhost"}, None),
        ({"name": "Ada"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_email_comes_only_from_a_verified_identity_claim(claims, expected) -> None:
    assert email_from_identity(claims) == expected


def test_identity_hash_is_salted_and_stable() -> None:
    first = hash_identity("Ada@Example.com", "salt-one-0123456789")
    assert first == hash_identity("ada@example.com", "salt-one-0123456789")
    assert first != hash_identity("ada@example.com", "salt-two-0123456789")
    assert len(first) == 32 and "ada" not in first
