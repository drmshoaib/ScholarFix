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


# Development mode signs every visitor in as one shared test account, so it must be asked for
# explicitly. A deployment with no configuration requires real sign-in.
DEV_MODE = _env_flag("REDPEN_DEV_MODE", default=False)


def _env_int(name: str, default: int) -> int:
    """Read a non-negative integer environment variable."""
    try:
        return max(int(os.getenv(name, default)), 0)
    except ValueError:
        return default


# Accounts and billing. The ledger defaults to the home directory, outside any synced folder.
DB_PATH = Path(os.getenv("SCHOLARFIX_DB_PATH", Path.home() / ".scholarfix" / "scholarfix.db"))
# A postgresql:// URL moves the ledger to PostgreSQL. It holds a password: never log it.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
FREE_TRIAL_WORDS = _env_int("FREE_TRIAL_WORDS", 1000)
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8501").strip()

# Address customers can write to, shown in the footer and legal pages when set.
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "").strip()


# AI rewriting
def _env_float(name: str, default: float) -> float:
    """Read a non-negative number from the environment."""
    try:
        return max(float(os.getenv(name, default)), 0.0)
    except ValueError:
        return default


# Seconds to wait for one OpenAI response, and how many times the SDK may retry a request that
# failed with a rate limit (429), a server error (5xx), a timeout or a dropped connection. A 429
# for an exhausted quota (insufficient_quota) is never retried.
OPENAI_TIMEOUT_SECONDS = _env_float("OPENAI_TIMEOUT_SECONDS", 60.0)
OPENAI_MAX_RETRIES = _env_int("OPENAI_MAX_RETRIES", 2)
# Most words one rewrite (one press of "Suggest a rewrite") may send, as a cost guard.
REWRITE_MAX_WORDS_PER_REQUEST = _env_int("REWRITE_MAX_WORDS_PER_REQUEST", 3000)

# Standard prices in US dollars per million tokens, as (input, output), read on 11 December 2026
# from https://developers.openai.com/api/docs/pricing. They are used only to estimate the cost of
# each rewrite. Set OPENAI_INPUT_USD_PER_MTOK and OPENAI_OUTPUT_USD_PER_MTOK when a price changes
# or the model is not listed here; an unlisted model is costed at the gpt-4o price.
OPENAI_PUBLISHED_PRICES_USD_PER_MTOK = {
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1": (2.00, 8.00),
    "gpt-4.1-mini": (0.40, 1.60),
}
_MODEL_PRICES = OPENAI_PUBLISHED_PRICES_USD_PER_MTOK.get(
    OPENAI_MODEL, OPENAI_PUBLISHED_PRICES_USD_PER_MTOK["gpt-4o"]
)
OPENAI_INPUT_USD_PER_MTOK = _env_float("OPENAI_INPUT_USD_PER_MTOK", _MODEL_PRICES[0])
OPENAI_OUTPUT_USD_PER_MTOK = _env_float("OPENAI_OUTPUT_USD_PER_MTOK", _MODEL_PRICES[1])
