"""Shared set-up for the test cases that run against a real PostgreSQL server.

They run only when ``TEST_DATABASE_URL`` names a disposable database, whose tables are
emptied before each test; CI sets it (.github/workflows/tests.yml). Never point it at a
database that holds anything you want to keep.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from accounts.store import AccountStore, open_store

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()

# Every table the migrations create, apart from schema_migrations. A new table goes here too;
# tests/test_postgres_dialect.py checks.
POSTGRES_TABLES = (
    "ledger", "pending_checkouts", "accounts", "purchases", "usage", "events",
    "finding_feedback", "trial_grants", "refunds_before_credit",
)

needs_postgres = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")

# For a fixture's params: every backend, the PostgreSQL one only with TEST_DATABASE_URL.
BACKENDS = ["sqlite", pytest.param("postgresql", marks=needs_postgres)]


def empty_postgres(tmp_path: Path) -> None:
    """Bring the test database to the latest schema and empty every table."""
    import psycopg

    open_store(TEST_DATABASE_URL, tmp_path / "unused.db")
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as connection:
        connection.execute(f"TRUNCATE {', '.join(POSTGRES_TABLES)}")


def backend_factory(backend: str, tmp_path: Path) -> Callable[[], AccountStore]:
    """Opens the same, initially empty, ledger afresh on each call."""
    if backend == "sqlite":
        return lambda: open_store(None, tmp_path / "nested" / "ledger.db")
    empty_postgres(tmp_path)
    return lambda: open_store(TEST_DATABASE_URL, tmp_path / "unused.db")
