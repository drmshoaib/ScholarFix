"""Central configuration for the RedPen / ScholarFix MVP."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - exercised only in minimal test envs
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False


ROOT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = ROOT_DIR / "assets"

load_dotenv(ROOT_DIR / ".env")

APP_NAME = "ScholarFix"
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o")


def _env_flag(name: str, default: bool = False) -> bool:
    """Read a boolean environment variable."""
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


DEV_MODE = _env_flag("REDPEN_DEV_MODE", default=True)


def _env_int(name: str, default: int) -> int:
    """Read a non-negative integer environment variable."""
    try:
        return max(int(os.getenv(name, default)), 0)
    except ValueError:
        return default


# Accounts and billing. The ledger defaults to the home directory, outside any synced folder.
DB_PATH = Path(os.getenv("SCHOLARFIX_DB_PATH", Path.home() / ".scholarfix" / "scholarfix.db"))
FREE_TRIAL_WORDS = _env_int("FREE_TRIAL_WORDS", 1000)
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8501").strip()
