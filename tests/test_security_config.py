"""Deployment settings and secrets in the repository."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib")  # Python 3.11 and later

PROJECT_ROOT = Path(__file__).resolve().parents[1]
STREAMLIT_CONFIG = PROJECT_ROOT / ".streamlit" / "config.toml"

# Provider key formats long enough not to match the short fakes used in tests.
SECRET_PATTERNS = re.compile(
    r"sk_live_[0-9A-Za-z]{16,}"
    r"|rk_live_[0-9A-Za-z]{16,}"
    r"|sk-(?:proj-)?[A-Za-z0-9_-]{32,}"
    r"|whsec_[A-Za-z0-9]{24,}"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|GOCSPX-[A-Za-z0-9_-]{20,}"
    r"|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)


def streamlit_config() -> dict:
    return tomllib.loads(STREAMLIT_CONFIG.read_text(encoding="utf-8"))


def test_streamlit_csrf_and_cors_protection_stay_on() -> None:
    server = streamlit_config().get("server", {})

    assert server.get("enableXsrfProtection", True) is True
    assert server.get("enableCORS", True) is True


@pytest.mark.xfail(
    strict=True, reason="SEC-8: tracebacks and error messages are shown to visitors"
)
def test_error_details_are_hidden_from_visitors() -> None:
    client = streamlit_config().get("client", {})

    assert client.get("showErrorDetails") in {"none", "type"}


@pytest.mark.xfail(
    strict=True,
    reason="SEC-7: Streamlit sends usage statistics from visitors' browsers by default",
)
def test_streamlit_usage_statistics_are_off() -> None:
    browser = streamlit_config().get("browser", {})

    assert browser.get("gatherUsageStats") is False


@pytest.mark.xfail(
    strict=True, reason="SEC-4: the example environment file turns development sign-in on"
)
def test_example_environment_does_not_turn_on_development_sign_in() -> None:
    example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    settings = dict(
        line.split("=", 1)
        for line in example.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )

    assert settings.get("REDPEN_DEV_MODE", "").strip().lower() not in {"1", "true", "yes", "on"}


def test_example_secrets_hold_only_placeholders() -> None:
    example = (PROJECT_ROOT / ".streamlit" / "secrets.toml.example").read_text(encoding="utf-8")
    auth = tomllib.loads(example)["auth"]

    for key in ("cookie_secret", "client_id", "client_secret"):
        assert auth[key].startswith("REPLACE_WITH_")


def test_no_provider_keys_in_tracked_files() -> None:
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            check=True,
        ).stdout.decode().split("\0")
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("git is not available")

    offenders = []
    for name in filter(None, tracked):
        path = PROJECT_ROOT / name
        if not path.is_file() or path.suffix in {".png", ".pdf", ".docx", ".ico"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if SECRET_PATTERNS.search(text):
            offenders.append(name)
    assert offenders == []


def test_local_secret_files_are_ignored_by_git() -> None:
    ignored = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()

    for entry in (".env", ".streamlit/secrets.toml", "*.db", "firebase_key.json"):
        assert entry in ignored
