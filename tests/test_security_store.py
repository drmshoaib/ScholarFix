"""SQL injection and account isolation in the word ledger (accounts/store.py).

Every statement takes user values as bound parameters, so these properties hold today.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from accounts.store import AccountStore, InsufficientBalance, _SqliteDialect

PAYLOADS = [
    "x' OR '1'='1",
    "a@b.c'; DROP TABLE ledger; --",
    'a@b.c"); DELETE FROM ledger; --',
    "%",
    "_",
    "*",
    "?",
    "%s",
    "' UNION SELECT 1000000, 'x', 'y' --",
    "victim@example.com' --",
    "\x00nul@example.com",
    "émile@exämple.com",
]


class RecordingDialect(_SqliteDialect):
    """SQLite, recording the text of every statement the store sends."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.statements: list[str] = []

    def sql(self, statement: str) -> str:
        self.statements.append(statement)
        return super().sql(statement)


@pytest.fixture
def store(tmp_path: Path) -> AccountStore:
    return AccountStore(tmp_path / "ledger.db")


def table_names(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {row[0] for row in rows}


@pytest.mark.parametrize("payload", PAYLOADS)
def test_hostile_values_are_stored_as_data(tmp_path: Path, payload: str) -> None:
    path = tmp_path / "ledger.db"
    store = AccountStore(path)
    store.add_words("victim@example.com", 5_000, "Purchase", ref="stripe:cs_victim")

    store.ensure_trial(payload, 100)
    store.add_words(payload, 7, payload, ref=payload)
    store.charge(payload, 3, payload)
    store.add_pending_checkout(payload, payload, payload)
    store.remove_pending_checkout(payload)

    assert {"ledger", "pending_checkouts"} <= table_names(path)
    assert store.balance(payload) == 104
    assert store.balance("victim@example.com") == 5_000
    assert [entry.delta for entry in store.history("victim@example.com")] == [5_000]
    assert {entry.reason for entry in store.history(payload)} == {payload, "Free trial"}
    assert store.pending_checkouts(payload) == []


def test_statements_never_contain_user_values(tmp_path: Path) -> None:
    dialect = RecordingDialect(tmp_path / "ledger.db")
    store = AccountStore(dialect=dialect)

    for payload in PAYLOADS:
        store.ensure_trial(payload, 10)
        store.add_words(payload, 5, f"reason {payload}", ref=f"ref {payload}")
        store.charge(payload, 1, f"charge {payload}")
        store.balance(payload)
        store.history(payload)
        store.add_pending_checkout(f"cs_{payload}", payload, f"plan {payload}")
        store.pending_checkouts(payload)
        store.remove_pending_checkout(f"cs_{payload}")

    assert dialect.statements
    for statement in dialect.statements:
        for payload in PAYLOADS:
            if len(payload) > 2:  # "%", "_" and "*" occur in ordinary SQL
                assert payload not in statement


def test_wildcards_and_case_do_not_reach_other_accounts(store: AccountStore) -> None:
    store.add_words("Alice@Example.com", 100, "Purchase")
    store.add_words("bob@example.com", 200, "Purchase")

    for probe in ("%", "_", "%@example.com", "alice@example.co_", "*"):
        assert store.balance(probe) == 0
        assert store.history(probe) == []
        with pytest.raises(InsufficientBalance):
            store.charge(probe, 1, "probe")
    assert store.balance("alice@example.com") == 100
    assert store.balance("bob@example.com") == 200


def test_charge_cannot_be_negative_or_used_to_credit(store: AccountStore) -> None:
    store.add_words("a@example.com", 50, "Purchase")

    assert store.charge("a@example.com", -1_000, "negative") == 50
    assert store.charge("a@example.com", 0, "zero") == 50
    with pytest.raises(ValueError):
        store.add_words("a@example.com", -5, "negative credit")
    assert store.balance("a@example.com") == 50


def test_a_payment_reference_cannot_be_credited_twice_to_different_accounts(
    store: AccountStore,
) -> None:
    assert store.add_words("buyer@example.com", 10_000, "Purchase", ref="stripe:cs_1")
    assert not store.add_words("thief@example.com", 10_000, "Purchase", ref="stripe:cs_1")

    assert store.balance("thief@example.com") == 0
    assert store.balance("buyer@example.com") == 10_000
