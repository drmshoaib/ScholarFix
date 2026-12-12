"""Create or upgrade the ScholarFix database schema.

Usage:

    python scripts/init_db.py           # apply pending migrations
    python scripts/init_db.py --check   # report the schema version; change nothing

The database is the one the app uses: PostgreSQL when DATABASE_URL is set (in the
environment or in .env), otherwise the SQLite file at SCHOLARFIX_DB_PATH. Migrations only
add tables and indexes, so this is safe to run against a live database and to run twice.
The app and the webhook also apply pending migrations when they start.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from accounts.migrations import LATEST_VERSION, MIGRATIONS  # noqa: E402
from accounts.store import DatabaseUnavailable, open_store, read_schema_version  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or upgrade the database schema.")
    parser.add_argument("--check", action="store_true", help="report only; change nothing")
    args = parser.parse_args(argv)

    target = "PostgreSQL (DATABASE_URL)" if config.DATABASE_URL else f"SQLite at {config.DB_PATH}"
    print(f"Database: {target}")
    timeout = config.DATABASE_CONNECT_TIMEOUT
    try:
        before = read_schema_version(config.DATABASE_URL, config.DB_PATH, timeout)
        if args.check:
            print(f"Schema version {before}; this code knows up to version {LATEST_VERSION}.")
            pending = [migration for migration in MIGRATIONS if migration.version > before]
            for migration in pending:
                print(f"  pending: {migration.version} ({migration.name})")
            return 1 if pending else 0
        store = open_store(config.DATABASE_URL, config.DB_PATH, connect_timeout=timeout)
        after = store.schema_version()
    except DatabaseUnavailable as exc:
        print(f"Error: {exc} Check DATABASE_URL and that the server accepts connections.")
        return 2
    except Exception as exc:  # noqa: BLE001 - the type only; messages can name the host
        print(f"Error: {type(exc).__name__}. The schema was not changed.")
        return 2
    if after > before:
        print(f"Applied migrations {before + 1} to {after}. Schema is at version {after}.")
    else:
        print(f"Nothing to do. Schema is at version {after}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
