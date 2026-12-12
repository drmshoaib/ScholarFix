"""Versioned, additive schema migrations for SQLite and PostgreSQL.

Each migration has a version number and the statements that create its tables and indexes,
written once per dialect. ``apply_migrations`` records what has been applied in the
``schema_migrations`` table and runs only the versions a database has not yet seen, in order,
inside one transaction.

Migration 1 is the schema the app used before versioning. Its statements use
``IF NOT EXISTS``, so an existing ledger is adopted as it stands and its data is kept.

Migrations only add tables, indexes and nullable columns. Older code that does not know
about a later migration keeps working against a newer database, so the app can be rolled
back without touching the data. A version the code does not know is left alone.

tests/test_postgres_dialect.py checks the PostgreSQL statements without a server, and CI runs
the PostgreSQL test cases against PostgreSQL 16 (.github/workflows/tests.yml).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SCHEMA_MIGRATIONS = """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        applied_at TEXT NOT NULL
    )
"""

_SQLITE_ID = "id INTEGER PRIMARY KEY AUTOINCREMENT"
_POSTGRES_ID = "id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"


@dataclass(frozen=True)
class Migration:
    """One schema version, with its statements for each dialect."""

    version: int
    name: str
    statements: tuple[str, ...]
    # Statements whose text differs between dialects are written with {id} and {bigint}.

    def for_dialect(self, dialect: str) -> list[str]:
        """The statements with the dialect's column types filled in."""
        if dialect == "sqlite":
            fill = {"id": _SQLITE_ID, "bigint": "INTEGER"}
        elif dialect == "postgresql":
            fill = {"id": _POSTGRES_ID, "bigint": "BIGINT"}
        else:
            raise ValueError(f"Unknown database dialect: {dialect}")
        return [statement.format(**fill) for statement in self.statements]


_INITIAL = Migration(
    version=1,
    name="ledger and pending checkouts",
    statements=(
        """
        CREATE TABLE IF NOT EXISTS ledger (
            {id},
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
    ),
)

_ACCOUNTS_PURCHASES_USAGE_ANALYTICS = Migration(
    version=2,
    name="accounts, purchases, usage, events and finding feedback",
    statements=(
        "CREATE INDEX IF NOT EXISTS pending_checkouts_email ON pending_checkouts (email)",
        """
        CREATE TABLE IF NOT EXISTS accounts (
            email TEXT PRIMARY KEY CHECK (length(email) BETWEEN 3 AND 320),
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL CHECK (last_seen_at >= created_at)
        )
        """,
        "CREATE INDEX IF NOT EXISTS accounts_created_at ON accounts (created_at)",
        # One row per Stripe Checkout Session. The ledger credit and the change to 'credited'
        # are made in one transaction; the ledger's UNIQUE ref stops a second credit.
        """
        CREATE TABLE IF NOT EXISTS purchases (
            {id},
            stripe_session_id TEXT NOT NULL UNIQUE
                CHECK (length(stripe_session_id) BETWEEN 1 AND 255),
            email TEXT NOT NULL CHECK (length(email) BETWEEN 3 AND 320),
            plan_id TEXT NOT NULL CHECK (length(plan_id) BETWEEN 1 AND 100),
            words INTEGER NOT NULL CHECK (words > 0),
            amount_total {bigint} CHECK (amount_total IS NULL OR amount_total >= 0),
            currency TEXT CHECK (currency IS NULL OR length(currency) = 3),
            status TEXT NOT NULL
                CHECK (status IN ('open', 'processing', 'credited', 'failed', 'expired')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            credited_at TEXT,
            CHECK ((status = 'credited') = (credited_at IS NOT NULL))
        )
        """,
        "CREATE INDEX IF NOT EXISTS purchases_email ON purchases (email)",
        "CREATE INDEX IF NOT EXISTS purchases_status_created ON purchases (status, created_at)",
        """
        CREATE TABLE IF NOT EXISTS usage (
            {id},
            email TEXT NOT NULL CHECK (length(email) BETWEEN 3 AND 320),
            words_charged INTEGER NOT NULL CHECK (words_charged >= 0),
            model TEXT NOT NULL CHECK (length(model) BETWEEN 1 AND 100),
            input_tokens INTEGER NOT NULL CHECK (input_tokens >= 0),
            output_tokens INTEGER NOT NULL CHECK (output_tokens >= 0),
            cost_micro_usd {bigint} NOT NULL CHECK (cost_micro_usd >= 0),
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS usage_email ON usage (email)",
        "CREATE INDEX IF NOT EXISTS usage_created_at ON usage (created_at)",
        # Analytics: an allow-listed event name, a salted hash of the user or a random
        # per-session id, and small numeric or enumerated properties as JSON. No text.
        """
        CREATE TABLE IF NOT EXISTS events (
            {id},
            event TEXT NOT NULL CHECK (length(event) BETWEEN 1 AND 40),
            user_hash TEXT CHECK (user_hash IS NULL OR length(user_hash) <= 64),
            session_id TEXT CHECK (session_id IS NULL OR length(session_id) <= 64),
            props TEXT NOT NULL DEFAULT '{{}}' CHECK (length(props) <= 2000),
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS events_event_created ON events (event, created_at)",
        "CREATE INDEX IF NOT EXISTS events_user_hash ON events (user_hash)",
        """
        CREATE TABLE IF NOT EXISTS finding_feedback (
            {id},
            finding_key TEXT NOT NULL CHECK (length(finding_key) BETWEEN 1 AND 64),
            category TEXT NOT NULL CHECK (length(category) BETWEEN 1 AND 40),
            severity TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
            useful INTEGER NOT NULL CHECK (useful IN (0, 1)),
            user_hash TEXT CHECK (user_hash IS NULL OR length(user_hash) <= 64),
            session_id TEXT CHECK (session_id IS NULL OR length(session_id) <= 64),
            created_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS finding_feedback_category ON finding_feedback (category)",
        "CREATE INDEX IF NOT EXISTS finding_feedback_user_hash ON finding_feedback (user_hash)",
    ),
)

_TRIAL_GRANTS = Migration(
    version=3,
    name="trial grants",
    statements=(
        # One row per person who has had the free trial, keyed by the salted hash of the
        # email that analytics uses. It holds no email address, and account deletion keeps
        # it, so deleting an account and signing in again gives no second trial (SEC-11).
        """
        CREATE TABLE IF NOT EXISTS trial_grants (
            email_hash TEXT PRIMARY KEY CHECK (length(email_hash) BETWEEN 1 AND 64),
            granted_at TEXT NOT NULL
        )
        """,
    ),
)

_REFUNDS = Migration(
    version=4,
    name="purchase payment intents and refunds",
    statements=(
        # The PaymentIntent links a refunded charge to its purchase. The refund columns hold
        # the total refunded so far (in the smallest currency unit), the words of the pack
        # that total covers, and when the last refund was recorded (SEC-16).
        "ALTER TABLE purchases ADD COLUMN payment_intent TEXT "
        "CHECK (payment_intent IS NULL OR length(payment_intent) BETWEEN 1 AND 255)",
        "CREATE INDEX IF NOT EXISTS purchases_payment_intent ON purchases (payment_intent)",
        "ALTER TABLE purchases ADD COLUMN refunded_amount {bigint} "
        "CHECK (refunded_amount IS NULL OR refunded_amount >= 0)",
        "ALTER TABLE purchases ADD COLUMN refunded_words INTEGER "
        "CHECK (refunded_words IS NULL OR refunded_words >= 0)",
        "ALTER TABLE purchases ADD COLUMN refunded_at TEXT",
    ),
)

_REFUNDS_BEFORE_CREDIT = Migration(
    version=5,
    name="refunds that arrive before the credit",
    statements=(
        # A refund whose payment matches no credited purchase yet, keyed by its PaymentIntent.
        # A Checkout Session stays "paid" after a refund, so without this record a late
        # webhook, the buyer's return or reconciliation would credit the refunded payment.
        # The credit applies it in the same transaction and fills in applied_at (ACC-4).
        # amount_refunded is the charge's total refunded so far, in the smallest currency
        # unit. No email address is kept.
        """
        CREATE TABLE IF NOT EXISTS refunds_before_credit (
            payment_intent TEXT PRIMARY KEY
                CHECK (length(payment_intent) BETWEEN 1 AND 255),
            charge_id TEXT NOT NULL CHECK (length(charge_id) BETWEEN 1 AND 255),
            amount {bigint} NOT NULL CHECK (amount >= 0),
            amount_refunded {bigint} NOT NULL CHECK (amount_refunded >= 0),
            fully_refunded INTEGER NOT NULL CHECK (fully_refunded IN (0, 1)),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            stripe_session_id TEXT,
            applied_at TEXT
        )
        """,
    ),
)

MIGRATIONS: tuple[Migration, ...] = (
    _INITIAL,
    _ACCOUNTS_PURCHASES_USAGE_ANALYTICS,
    _TRIAL_GRANTS,
    _REFUNDS,
    _REFUNDS_BEFORE_CREDIT,
)
LATEST_VERSION = MIGRATIONS[-1].version


def _check_order(migrations: tuple[Migration, ...]) -> None:
    versions = [migration.version for migration in migrations]
    if versions != list(range(1, len(versions) + 1)):
        raise RuntimeError("Migrations must be numbered 1, 2, 3, ... without gaps or repeats.")


_check_order(MIGRATIONS)


def applied_versions(connection: Any) -> set[int]:
    """Versions recorded in ``schema_migrations``; the table must exist."""
    rows = connection.execute("SELECT version FROM schema_migrations").fetchall()
    return {int(row[0]) for row in rows}


def apply_migrations(
    connection: Any,
    dialect: str,
    placeholder: str,
    now: str,
    migrations: tuple[Migration, ...] = MIGRATIONS,
) -> list[int]:
    """Apply the migrations this database lacks and return their versions.

    The caller opens the transaction (holding whatever lock keeps two processes from
    migrating at once) and commits or rolls back afterwards.
    """
    connection.execute(SCHEMA_MIGRATIONS)
    done = applied_versions(connection)
    record = (
        "INSERT INTO schema_migrations (version, name, applied_at) "
        f"VALUES ({placeholder}, {placeholder}, {placeholder})"
    )
    applied = []
    for migration in migrations:
        if migration.version in done:
            continue
        for statement in migration.for_dialect(dialect):
            connection.execute(statement)
        connection.execute(record, (migration.version, migration.name, now))
        applied.append(migration.version)
    return applied
