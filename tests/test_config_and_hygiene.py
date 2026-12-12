"""Configuration and repository hygiene tests."""

from __future__ import annotations

import importlib
import re
import subprocess
from pathlib import Path

import pytest

import config
from billing.plans import load_plans, price_env_name, price_overrides

PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Every setting the templates must document.
SETTINGS = (
    "APP_ENV",
    "APP_BASE_URL",
    "CONTACT_EMAIL",
    "DATABASE_URL",
    "STRIPE_SECRET_KEY",
    "STRIPE_WEBHOOK_SECRET",
    "STRIPE_PRICE_PACK_SMALL",
    "STRIPE_PRICE_PACK_LARGE",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_TIMEOUT_SECONDS",
    "OPENAI_MAX_RETRIES",
    "REWRITE_MAX_WORDS_PER_REQUEST",
    "OPENAI_INPUT_USD_PER_MTOK",
    "OPENAI_OUTPUT_USD_PER_MTOK",
    "SENTRY_DSN",
    "ADMIN_EMAILS",
    "ANALYTICS_SALT",
)

GOOD_PRODUCTION = {
    "APP_ENV": "production",
    "DATABASE_URL": "postgresql://user:pw-s3cret@db.example/scholarfix?sslmode=require",
    "STRIPE_SECRET_KEY": "sk_live_s3cretvalue",
    "STRIPE_WEBHOOK_SECRET": "whsec_s3cretvalue",
    "STRIPE_PRICE_PACK_SMALL": "price_live_small",
    "STRIPE_PRICE_PACK_LARGE": "price_live_large",
    "ANALYTICS_SALT": "a-long-random-salt-s3cret",
    "APP_BASE_URL": "https://scholarfix.streamlit.app",
    "OPENAI_API_KEY": "sk-proj-s3cretvalue",
    "CONTACT_EMAIL": "support@example.com",
    "ADMIN_EMAILS": "owner@example.com",
}


def test_config_paths_are_pathlib_paths() -> None:
    assert isinstance(config.ROOT_DIR, Path)
    assert isinstance(config.ASSETS_DIR, Path)
    assert config.ROOT_DIR == PROJECT_ROOT


def test_requirements_are_reproducible() -> None:
    # requirements_clean.txt duplicated requirements.txt and has been removed; the pins
    # now live in requirements.txt itself.
    assert not (PROJECT_ROOT / "requirements_clean.txt").exists()
    requirements = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")

    assert "file" + ":///" not in requirements
    assert "scispacy" not in requirements.lower()
    assert "fpdf" not in requirements.lower()
    assert "python-dotenv" in requirements


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-webhook.txt"])
def test_every_requirement_is_pinned_exactly(name: str) -> None:
    # A range let CI install Streamlit 1.68 and PyMuPDF 1.28, which the code had never run
    # on; Streamlit Community Cloud would do the same. Each package is pinned to one version.
    lines = [
        line.strip()
        for line in (PROJECT_ROOT / name).read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]

    assert lines
    for line in lines:
        assert re.fullmatch(r"[A-Za-z0-9_.\-]+(\[[a-z0-9,\-]+\])?==\d+(\.\d+)*", line), line


def test_the_app_and_the_webhook_pin_shared_packages_alike() -> None:
    def pins(name: str) -> dict[str, str]:
        found = {}
        for line in (PROJECT_ROOT / name).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                package, version = line.split("==")
                found[package.split("[")[0].lower()] = version
        return found

    app, webhook = pins("requirements.txt"), pins("requirements-webhook.txt")
    for package in app.keys() & webhook.keys():
        assert app[package] == webhook[package], package


def test_pyproject_matches_requirements() -> None:
    pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for line in (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            assert f'"{line}"' in pyproject, line


def test_readme_documents_canonical_run_command() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "streamlit run app.py" in readme
    assert "firebase_key.json" not in readme.lower()


def test_gitignore_protects_local_secrets() -> None:
    gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")

    assert ".env" in gitignore
    assert "firebase_key.json" in gitignore
    assert "venv/" in gitignore


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.production",
        ".streamlit/secrets.toml",
        "firebase_key.json",
        "serviceAccountKey.json",
        "client_secret_123.apps.json",
        "server.pem",
        "private.key",
        "scholarfix.db",
        "scholarfix.db-wal",
        "backup.dump",
    ],
)
def test_secret_and_data_files_cannot_be_committed(path: str) -> None:
    result = subprocess.run(
        ["git", "check-ignore", "-q", path], cwd=PROJECT_ROOT, check=False
    )
    assert result.returncode == 0, f"{path} is not ignored"


@pytest.mark.parametrize(
    "path", [".env.example", ".streamlit/secrets.toml.example", ".streamlit/config.toml"]
)
def test_templates_are_not_ignored(path: str) -> None:
    result = subprocess.run(["git", "check-ignore", "-q", path], cwd=PROJECT_ROOT, check=False)
    assert result.returncode == 1, f"{path} is ignored"


@pytest.mark.parametrize("name", [".env.example", ".streamlit/secrets.toml.example"])
def test_templates_document_every_setting(name: str) -> None:
    text = (PROJECT_ROOT / name).read_text(encoding="utf-8")

    for setting in SETTINGS:
        assert setting in text, f"{setting} missing from {name}"
    if name.endswith(".toml.example"):
        assert "[auth]" in text and "redirect_uri" in text
        # Top-level keys must come before [auth], or TOML puts them inside it.
        top, _, auth = text.partition("\n[auth]\n")
        assert "APP_ENV =" in top and "DATABASE_URL =" in top
        assert "APP_ENV" not in auth


def test_secrets_template_is_valid_toml_with_string_values() -> None:
    tomllib = pytest.importorskip("tomllib")
    data = tomllib.loads(
        (PROJECT_ROOT / ".streamlit" / "secrets.toml.example").read_text(encoding="utf-8")
    )

    assert set(data["auth"]) >= {"redirect_uri", "cookie_secret", "client_id", "client_secret"}
    for key, value in data.items():
        if key != "auth":
            assert isinstance(value, str), f"{key} must be a quoted string"


def test_dev_mode_is_off_unless_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dotenv.load_dotenv", lambda *_args, **_kwargs: False)
    monkeypatch.delenv("REDPEN_DEV_MODE", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("APP_BASE_URL", raising=False)  # the default is a localhost address
    try:
        assert importlib.reload(config).DEV_MODE is False
        monkeypatch.setenv("REDPEN_DEV_MODE", "true")
        assert importlib.reload(config).DEV_MODE is True
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_dev_mode_is_never_active_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dotenv.load_dotenv", lambda *_args, **_kwargs: False)
    monkeypatch.setenv("REDPEN_DEV_MODE", "true")
    monkeypatch.setenv("APP_ENV", "Production")
    try:
        reloaded = importlib.reload(config)
        assert reloaded.APP_ENV == "production" and reloaded.IS_PRODUCTION
        assert reloaded.DEV_MODE is False
    finally:
        monkeypatch.undo()
        importlib.reload(config)


@pytest.mark.parametrize(
    ("base_url", "active"),
    [
        ("http://localhost:8501", True),
        ("http://127.0.0.1:8501", True),
        ("http://[::1]:8501", True),
        ("https://scholarfix.streamlit.app", False),
        ("http://0.0.0.0:8501", False),
        ("http://localhost@scholarfix.example/", False),
        ("http://app.localhost:8501", False),
        ("", False),
    ],
)
def test_dev_mode_works_only_on_a_localhost_address(
    monkeypatch: pytest.MonkeyPatch, base_url: str, active: bool
) -> None:
    """SEC-4: development sign-in is ignored on any other address, whatever APP_ENV says."""
    monkeypatch.setattr("dotenv.load_dotenv", lambda *_args, **_kwargs: False)
    monkeypatch.setenv("REDPEN_DEV_MODE", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("APP_BASE_URL", base_url)
    try:
        assert importlib.reload(config).DEV_MODE is active
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_dev_mode_away_from_localhost_is_reported_in_development() -> None:
    environ = {"REDPEN_DEV_MODE": "true", "APP_BASE_URL": "https://scholarfix.example"}

    problems = config.validate("development", environ)

    assert [(p.setting, p.critical) for p in problems] == [("REDPEN_DEV_MODE", False)]
    assert config.validate("development", {"REDPEN_DEV_MODE": "true"}) == []


def test_settings_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dotenv.load_dotenv", lambda *_args, **_kwargs: False)
    monkeypatch.setenv("ADMIN_EMAILS", " Owner@Example.com, second@example.com ,")
    monkeypatch.setenv("STRIPE_PRICE_PACK_SMALL", "price_from_env")
    monkeypatch.setenv("DATABASE_CONNECT_TIMEOUT", "0")
    try:
        reloaded = importlib.reload(config)
        assert reloaded.ADMIN_EMAILS == {"owner@example.com", "second@example.com"}
        assert reloaded.STRIPE_PRICE_IDS == {"pack_small": "price_from_env"}
        assert reloaded.DATABASE_CONNECT_TIMEOUT == 1
    finally:
        monkeypatch.undo()
        importlib.reload(config)


def test_price_ids_from_the_environment_override_the_placeholders() -> None:
    path = PROJECT_ROOT / "assets" / "billing_plans.json"
    environ = {"STRIPE_PRICE_PACK_SMALL": " price_test_small ", "STRIPE_PRICE_PACK_LARGE": ""}

    overrides = price_overrides(environ, ["pack_small", "pack_large"])
    plans = load_plans(path, overrides)

    assert price_env_name("pack-small") == "STRIPE_PRICE_PACK_SMALL"
    assert overrides == {"pack_small": "price_test_small"}
    assert plans["pack_small"].configured and plans["pack_small"].words == 10_000
    assert not plans["pack_large"].configured


def messages(problems) -> str:
    return "\n".join(str(problem) for problem in problems)


def test_development_needs_no_credentials() -> None:
    assert config.validate("development", {}) == []


def test_complete_production_settings_pass() -> None:
    problems = config.validate("production", GOOD_PRODUCTION, auth_configured=True)

    assert problems == []


def test_empty_production_settings_are_refused_without_showing_values() -> None:
    problems = config.validate(
        "production", {"REDPEN_DEV_MODE": "true"}, auth_configured=False
    )
    critical = {problem.setting for problem in problems if problem.critical}
    warnings = {problem.setting for problem in problems if not problem.critical}

    assert critical == {
        "DATABASE_URL", "REDPEN_DEV_MODE", "ANALYTICS_SALT", "APP_BASE_URL", "[auth]",
        "OPENAI_API_KEY",
    }
    assert warnings == {"STRIPE_SECRET_KEY", "CONTACT_EMAIL", "ADMIN_EMAILS"}


@pytest.mark.parametrize(
    ("change", "setting"),
    [
        ({"STRIPE_WEBHOOK_SECRET": ""}, "STRIPE_WEBHOOK_SECRET"),
        ({"STRIPE_PRICE_PACK_LARGE": ""}, "STRIPE_PRICE_*"),
        ({"STRIPE_SECRET_KEY": "sk_test_s3cretvalue"}, "STRIPE_SECRET_KEY"),
        ({"DATABASE_URL": "mysql://user:pw-s3cret@db/x"}, "DATABASE_URL"),
        ({"ANALYTICS_SALT": "short"}, "ANALYTICS_SALT"),
        ({"APP_BASE_URL": "http://localhost:8501"}, "APP_BASE_URL"),
        ({"APP_BASE_URL": "https://localhost:8501"}, "APP_BASE_URL"),
        ({"APP_BASE_URL": "http://scholarfix.example"}, "APP_BASE_URL"),
        ({"REDPEN_DEV_MODE": "1"}, "REDPEN_DEV_MODE"),
    ],
)
def test_each_unsafe_production_setting_is_critical(change: dict, setting: str) -> None:
    problems = config.validate("production", {**GOOD_PRODUCTION, **change}, auth_configured=True)

    assert [p.setting for p in problems if p.critical] == [setting]
    assert "s3cret" not in messages(problems)


@pytest.mark.parametrize(
    "secret",
    ["REPLACE_WITH_A_LONG_RANDOM_STRING", "replace-me-s3cret", "short-s3cret", " " * 40],
)
def test_a_weak_cookie_secret_stops_production(secret: str) -> None:
    """SEC-10: a placeholder or short [auth] cookie_secret is refused, and never shown."""
    problems = config.validate(
        "production", GOOD_PRODUCTION, auth_configured=True, cookie_secret=secret
    )

    assert [(p.setting, p.critical) for p in problems] == [("[auth] cookie_secret", True)]
    assert secret.strip() not in messages(problems) or not secret.strip()


def test_a_strong_cookie_secret_passes() -> None:
    secret = "k3Jx9-qWv0pL2mZ8rT6yB4nC1dF7gH5jS0aE3uI9oPq"
    assert len(secret) >= config.MIN_COOKIE_SECRET_LENGTH

    assert config.validate(
        "production", GOOD_PRODUCTION, auth_configured=True, cookie_secret=secret
    ) == []
    # Unreadable (None) is not checked; the [auth] check covers a missing block.
    assert config.validate("production", GOOD_PRODUCTION, auth_configured=True) == []


def test_cookie_secret_is_read_from_the_auth_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    import streamlit

    from accounts.auth import auth_cookie_secret

    monkeypatch.setattr(streamlit, "secrets", {"auth": {"cookie_secret": "abc"}})
    assert auth_cookie_secret() == "abc"
    monkeypatch.setattr(streamlit, "secrets", {"auth": {"client_id": "x"}})
    assert auth_cookie_secret() is None
    monkeypatch.setattr(streamlit, "secrets", {})
    assert auth_cookie_secret() is None


def test_a_live_key_is_refused_outside_production() -> None:
    problems = config.validate("development", {"STRIPE_SECRET_KEY": "sk_live_s3cretvalue"})

    assert [(p.setting, p.critical) for p in problems] == [("STRIPE_SECRET_KEY", True)]
    assert "live key" in messages(problems) and "s3cret" not in messages(problems)


def test_unknown_environment_is_reported() -> None:
    problems = config.validate("staging", {})

    assert [p.setting for p in problems] == ["APP_ENV"]


def test_webhook_secret_format_is_checked() -> None:
    problems = config.validate("development", {"STRIPE_WEBHOOK_SECRET": "not-a-secret"})

    assert [(p.setting, p.critical) for p in problems] == [("STRIPE_WEBHOOK_SECRET", False)]
