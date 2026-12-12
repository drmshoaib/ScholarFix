"""Central configuration for ScholarFix.

Every setting is read from the environment. Locally a ``.env`` file fills it in. On
Streamlit Community Cloud, ``streamlit run`` copies each top-level string or number in the
app's secrets into the environment before this module is imported, so the same names work
there; nested blocks such as ``[auth]`` are not copied and are read by Streamlit itself.
TOML booleans are not copied either, so write flags as strings, for example ``"true"``.

``validate`` lists what is missing or unsafe for an environment, naming settings but never
showing their values.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - exercised only in minimal test envs
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False


ROOT_DIR = Path(__file__).resolve().parent
ASSETS_DIR = ROOT_DIR / "assets"
BILLING_PLANS_PATH = ASSETS_DIR / "billing_plans.json"

load_dotenv(ROOT_DIR / ".env")

LOGGER = logging.getLogger(__name__)

APP_NAME = "ScholarFix"
DEVELOPMENT = "development"
PRODUCTION = "production"
APP_ENVIRONMENTS = (DEVELOPMENT, PRODUCTION)
DEFAULT_BASE_URL = "http://localhost:8501"
# Hosts that mean "this machine". Development sign-in works only when the app's address is one.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _env_flag(name: str, default: bool = False, environ: Mapping[str, str] | None = None) -> bool:
    """Read a boolean environment variable."""
    value = (os.environ if environ is None else environ).get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    """Read a non-negative integer environment variable."""
    try:
        return max(int(os.getenv(name, default)), 0)
    except ValueError:
        return default


def _env_str(name: str, environ: Mapping[str, str] | None = None) -> str:
    return ((os.environ if environ is None else environ).get(name) or "").strip()


def _app_env(environ: Mapping[str, str] | None = None) -> str:
    return _env_str("APP_ENV", environ).lower() or DEVELOPMENT


def _base_url(environ: Mapping[str, str] | None = None) -> str:
    """APP_BASE_URL as the app uses it: the default when unset, as written when set."""
    value = (os.environ if environ is None else environ).get("APP_BASE_URL")
    return DEFAULT_BASE_URL if value is None else value.strip()


def is_loopback_url(url: str) -> bool:
    """Whether ``url`` is an http(s) address on this machine: localhost, 127.0.0.1 or ::1."""
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and host in LOOPBACK_HOSTS


def _dev_mode(environ: Mapping[str, str] | None = None) -> bool:
    """Whether development sign-in is on.

    It must be asked for with REDPEN_DEV_MODE, APP_ENV must not be production, and APP_BASE_URL
    must be a localhost address. A deployment copied from a local .env therefore keeps real
    sign-in; ``validate`` reports the ignored setting so that it reaches the log.
    """
    return (
        _env_flag("REDPEN_DEV_MODE", environ=environ)
        and _app_env(environ) != PRODUCTION
        and is_loopback_url(_base_url(environ))
    )


# development (the default) or production. Production refuses development sign-in and
# test Stripe keys, and the app stops with a clear message if a critical setting is missing.
APP_ENV = _app_env()
IS_PRODUCTION = APP_ENV == PRODUCTION

OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o")

# Development mode signs every visitor in as one shared test account, so it must be asked for
# explicitly, and it is never active in production or on an address other than localhost,
# whatever the setting says (SEC-4).
DEV_MODE = _dev_mode()

# Accounts and billing. The ledger defaults to the home directory, outside any synced folder.
DB_PATH = Path(os.getenv("SCHOLARFIX_DB_PATH", Path.home() / ".scholarfix" / "scholarfix.db"))
# A postgresql:// URL moves the ledger to PostgreSQL. It holds a password: never log it.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
# Seconds to wait for PostgreSQL before treating it as unavailable.
DATABASE_CONNECT_TIMEOUT = max(_env_int("DATABASE_CONNECT_TIMEOUT", 5), 1)
FREE_TRIAL_WORDS = _env_int("FREE_TRIAL_WORDS", 1000)
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
# Signing secret of the webhook endpoint (whsec_...), used by webhook_app.py.
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
APP_BASE_URL = _base_url()

# Address customers can write to, shown in the footer and legal pages when set.
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "").strip()

# Optional error monitoring (Sentry). Off when blank.
SENTRY_DSN = os.getenv("SENTRY_DSN", "").strip()
# Signed-in emails allowed to open ?page=admin, separated by commas.
ADMIN_EMAILS = frozenset(
    address.strip().lower() for address in os.getenv("ADMIN_EMAILS", "").split(",")
    if address.strip()
)
# Secret mixed into the hashes that stand in for users in analytics and deleted purchases.
ANALYTICS_SALT = os.getenv("ANALYTICS_SALT", "").strip()


def stripe_price_ids(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Price IDs set by ``STRIPE_PRICE_<PLAN ID>`` for the plans in billing_plans.json."""
    from billing.plans import plan_ids_in, price_overrides

    return price_overrides(os.environ if environ is None else environ,
                           plan_ids_in(BILLING_PLANS_PATH))


STRIPE_PRICE_IDS = stripe_price_ids()


@dataclass(frozen=True)
class Problem:
    """A missing or unsafe setting. The message names settings and never shows values."""

    setting: str
    message: str
    critical: bool = True

    def __str__(self) -> str:
        return self.message


def _is_local_url(url: str) -> bool:
    host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
    return host in {"localhost", "127.0.0.1", "0.0.0.0", "[::1]"} or host.endswith(".localhost")


# Streamlit signs the sign-in cookies with [auth] cookie_secret; a guessable one lets anyone
# forge a sign-in (SEC-10).
MIN_COOKIE_SECRET_LENGTH = 32


def weak_cookie_secret(secret: str) -> bool:
    """Whether a cookie secret is a template placeholder or too short to be safe."""
    secret = secret.strip()
    return secret.upper().startswith("REPLACE") or len(secret) < MIN_COOKIE_SECRET_LENGTH


def _database_url_problems(env: Mapping[str, str]) -> list[Problem]:
    """Production needs PostgreSQL: a SQLite file on these hosts is lost on restart."""
    database_url = _env_str("DATABASE_URL", env)
    if not database_url:
        return [Problem(
            "DATABASE_URL",
            "DATABASE_URL is not set, so accounts and purchases would be kept in a local file "
            "that a restart can wipe. Set it to a PostgreSQL URL.",
        )]
    if not database_url.lower().startswith(("postgresql://", "postgres://")):
        return [Problem("DATABASE_URL", "DATABASE_URL must start with postgresql://.")]
    return []


def webhook_problems(
    app_env: str | None = None, environ: Mapping[str, str] | None = None
) -> list[Problem]:
    """List the problems with the webhook service's configuration for ``app_env``.

    In production the service must write to the app's PostgreSQL database and must have its
    signing secret, so both are critical and stop it (ACC-5); the database check is the one
    ``validate`` uses for the app. Elsewhere a missing secret is a warning and SQLite is
    allowed. No message contains a setting's value.
    """
    env = os.environ if environ is None else environ
    app_env = (app_env or _app_env(env)).strip().lower()
    production = app_env == PRODUCTION
    problems: list[Problem] = []
    if app_env not in APP_ENVIRONMENTS:
        problems.append(Problem("APP_ENV", "APP_ENV must be development or production."))
    if production:
        problems += _database_url_problems(env)
    webhook_secret = _env_str("STRIPE_WEBHOOK_SECRET", env)
    if not webhook_secret:
        problems.append(Problem(
            "STRIPE_WEBHOOK_SECRET",
            "STRIPE_WEBHOOK_SECRET is not set, so every webhook would be refused and payments "
            "would be credited only when customers return to the app.",
            critical=production,
        ))
    elif not webhook_secret.startswith("whsec_"):
        problems.append(Problem(
            "STRIPE_WEBHOOK_SECRET", "STRIPE_WEBHOOK_SECRET should start with whsec_.",
            critical=False,
        ))
    if production and len(_env_str("ANALYTICS_SALT", env)) < 16:
        problems.append(Problem(
            "ANALYTICS_SALT",
            "ANALYTICS_SALT should be the app's value, at least 16 characters; purchase "
            "events would otherwise be recorded under a different pseudonym.",
            critical=False,
        ))
    return problems


def validate(
    app_env: str | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    auth_configured: bool | None = None,
    cookie_secret: str | None = None,
    plans_path: Path = BILLING_PLANS_PATH,
) -> list[Problem]:
    """List the problems with the configuration for ``app_env``.

    ``environ`` defaults to the process environment. ``auth_configured`` says whether the
    ``[auth]`` block exists in the Streamlit secrets, and ``cookie_secret`` is its
    ``cookie_secret`` (``None``: not checked). Critical problems stop the app in production;
    the others are logged. No message contains a setting's value.
    """
    from billing.plans import load_plans, price_overrides
    from billing.stripe_gateway import stripe_key_problem

    env = os.environ if environ is None else environ
    app_env = (app_env or _app_env(env)).strip().lower()
    problems: list[Problem] = []

    if app_env not in APP_ENVIRONMENTS:
        problems.append(Problem("APP_ENV", "APP_ENV must be development or production."))

    stripe_key = _env_str("STRIPE_SECRET_KEY", env)
    key_problem = stripe_key_problem(stripe_key, app_env)
    if key_problem:
        problems.append(Problem("STRIPE_SECRET_KEY", key_problem))
    webhook_secret = _env_str("STRIPE_WEBHOOK_SECRET", env)
    if webhook_secret and not webhook_secret.startswith("whsec_"):
        problems.append(
            Problem("STRIPE_WEBHOOK_SECRET",
                    "STRIPE_WEBHOOK_SECRET should start with whsec_.", critical=False)
        )

    if app_env != PRODUCTION:
        if _env_flag("REDPEN_DEV_MODE", environ=env) and not is_loopback_url(_base_url(env)):
            problems.append(Problem(
                "REDPEN_DEV_MODE",
                "REDPEN_DEV_MODE is ignored because APP_BASE_URL is not a localhost address. "
                "Development sign-in works only on localhost, 127.0.0.1 or [::1].",
                critical=False,
            ))
        return problems

    problems += _database_url_problems(env)

    if _env_flag("REDPEN_DEV_MODE", environ=env):
        problems.append(Problem(
            "REDPEN_DEV_MODE",
            "REDPEN_DEV_MODE is on. Development sign-in is never used in production; "
            "remove the setting.",
        ))

    if stripe_key:
        if not webhook_secret:
            problems.append(Problem(
                "STRIPE_WEBHOOK_SECRET",
                "STRIPE_SECRET_KEY is set but STRIPE_WEBHOOK_SECRET is not, so payments from "
                "customers who do not return to the app would not be credited promptly.",
            ))
        plans = load_plans(plans_path)
        plans = load_plans(plans_path, price_overrides(env, list(plans)))
        unpriced = sorted(plan.id for plan in plans.values() if not plan.configured)
        if not plans or unpriced:
            names = ", ".join(f"STRIPE_PRICE_{plan_id.upper()}" for plan_id in unpriced)
            problems.append(Problem(
                "STRIPE_PRICE_*",
                "Some word packs still have placeholder Price IDs. Set "
                f"{names or 'the Price IDs'} to live-mode Price IDs.",
            ))
    else:
        problems.append(Problem(
            "STRIPE_SECRET_KEY", "STRIPE_SECRET_KEY is not set, so words cannot be bought.",
            critical=False,
        ))

    salt = _env_str("ANALYTICS_SALT", env)
    if len(salt) < 16:
        problems.append(Problem(
            "ANALYTICS_SALT",
            "ANALYTICS_SALT must be a random string of at least 16 characters; it keeps the "
            "hashes that stand in for users from being reversed.",
        ))

    base_url = _env_str("APP_BASE_URL", env)
    if not base_url or not base_url.startswith("https://") or _is_local_url(base_url):
        problems.append(Problem(
            "APP_BASE_URL",
            "APP_BASE_URL must be the public https:// address of the app; Stripe sends "
            "customers back to it after payment.",
        ))

    if auth_configured is False:
        problems.append(Problem(
            "[auth]", "The [auth] block is missing from the Streamlit secrets, so nobody can "
            "sign in.",
        ))
    if cookie_secret is not None and weak_cookie_secret(cookie_secret):
        problems.append(Problem(
            "[auth] cookie_secret",
            "The cookie_secret in the [auth] block of the Streamlit secrets is a placeholder "
            f"or shorter than {MIN_COOKIE_SECRET_LENGTH} characters. Anyone who knows it can "
            "sign in as any user. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(48))"',
        ))

    if not _env_str("OPENAI_API_KEY", env):
        problems.append(Problem(
            "OPENAI_API_KEY", "OPENAI_API_KEY is not set, so rewrites cannot run.",
        ))

    if not _env_str("CONTACT_EMAIL", env):
        problems.append(Problem(
            "CONTACT_EMAIL", "CONTACT_EMAIL is not set; the legal pages show no contact address.",
            critical=False,
        ))
    if not _env_str("ADMIN_EMAILS", env):
        problems.append(Problem(
            "ADMIN_EMAILS", "ADMIN_EMAILS is not set, so nobody can open the admin page.",
            critical=False,
        ))
    return problems


LEGAL_DIR = ASSETS_DIR / "legal"
OWNER_PLACEHOLDER = "[OWNER:"
_EDITOR_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)


def legal_placeholder_problems(
    app_env: str | None = None, legal_dir: Path | None = None
) -> list[Problem]:
    """A problem naming the legal pages that still hold ``[OWNER: ...]`` placeholders.

    The placeholders stand for facts only the owner can supply: the operator's name and
    address, the refund policy, the liability cap and the governing law. Critical in
    production, where terms that say "[OWNER: refund policy]" cannot be shown to paying
    customers; a warning otherwise. Editor comments, which visitors never see, are ignored.
    """
    pending = sorted(
        path.name
        for path in Path(legal_dir or LEGAL_DIR).glob("*.md")
        if OWNER_PLACEHOLDER in _EDITOR_COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
    )
    if not pending:
        return []
    return [Problem(
        "assets/legal",
        f"The legal pages {', '.join(pending)} in assets/legal still hold {OWNER_PLACEHOLDER} "
        "...] placeholders. The owner must fill them in (operator, address, refund policy, "
        "liability cap, governing law) before the app runs in production.",
        critical=(app_env or APP_ENV).strip().lower() == PRODUCTION,
    )]


_reported: set[str] = set()


def startup_problems(
    auth_configured: bool | None = None, cookie_secret: str | None = None
) -> list[Problem]:
    """Critical problems for this process's environment; others are logged once.

    In development only an unsafe Stripe key counts as critical; legal placeholders are
    critical in production only.
    """
    problems = validate(APP_ENV, auth_configured=auth_configured, cookie_secret=cookie_secret)
    problems += legal_placeholder_problems(APP_ENV)
    for problem in problems:
        if problem.message not in _reported:
            _reported.add(problem.message)
            LOGGER.warning("Configuration: %s", problem.message)
    return [problem for problem in problems if problem.critical]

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
# Rewrite requests an account may make in an hour that end with no words charged (every
# paragraph failed, was rejected or came back unchanged). They cost the service tokens but
# the customer nothing, so past this number rewriting waits. Counted from the usage table, so
# a reload does not reset it. 0 turns the limit off (ACC-7).
UNCHARGED_REWRITES_PER_HOUR = _env_int("UNCHARGED_REWRITES_PER_HOUR", 10)

# Upload limits (SEC-2). Streamlit refuses uploads over 25 MB (.streamlit/config.toml); these
# bound what a file may unpack to, and are checked while it is read. Each is generous for a long
# thesis: a 300-page thesis has about 100,000 words, or 650,000 characters.
MAX_PDF_PAGES = _env_int("MAX_PDF_PAGES", 1000)
# Characters of extracted text: about 300,000 words.
MAX_EXTRACTED_CHARS = _env_int("MAX_EXTRACTED_CHARS", 2_000_000)
# What the parts of a Word file may unpack to in total, in MB. Pictures are stored packed, so a
# 25 MB file of pictures unpacks to little more than 25 MB.
MAX_DOCX_UNPACKED_BYTES = _env_int("MAX_DOCX_UNPACKED_MB", 100) * 1024 * 1024
# LaTeX source, in MB, refused before it is decoded. A whole thesis in one file is about 2 MB.
MAX_LATEX_BYTES = _env_int("MAX_LATEX_MB", 5) * 1024 * 1024
# Characters of LaTeX source once simple macros are expanded, checked as each one is expanded.
MAX_MACRO_EXPANSION_CHARS = _env_int("MAX_MACRO_EXPANSION_CHARS", 5_000_000)
# Drawing instructions of one PDF page once unpacked, in MB. A page of text needs well under
# 1 MB; detailed vector maps and plots a few MB.
MAX_PDF_PAGE_BYTES = _env_int("MAX_PDF_PAGE_MB", 10) * 1024 * 1024

# Reference verification. Each run looks up to 50 references in Crossref, so a visitor may
# start this many runs an hour in one session (SEC-5). The pace of requests across all sessions
# follows Crossref's pool limits; see feedback.reference_checker. Set CROSSREF_MAILTO to a
# monitored address to use the faster polite pool.
REFERENCE_CHECKS_PER_HOUR = _env_int("REFERENCE_CHECKS_PER_HOUR", 5)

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
