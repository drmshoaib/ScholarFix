"""Privacy notice, terms of use and footer links."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LEGAL_DIR = PROJECT_ROOT / "assets" / "legal"
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

testing = pytest.importorskip("streamlit.testing.v1")


PLACEHOLDER_RE = re.compile(r"\[OWNER: ([^\]]+)\]")
COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)
# Only these details are left for the owner; everything else describes the app as built.
ALLOWED_PLACEHOLDERS = {
    "operator legal name",
    "operator address",
    "company number",
    "effective date",
    "supervisory authority",
    "governing law and courts",
    "liability cap",
    "refund policy",
}


def page_body(name: str) -> str:
    """The text a visitor sees: the file without its editor comments."""
    return COMMENT_RE.sub("", (LEGAL_DIR / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["privacy.md", "terms.md"])
def test_legal_files_exist_without_email_addresses(name: str) -> None:
    text = (LEGAL_DIR / name).read_text(encoding="utf-8")

    assert text.strip()
    assert "{{CONTACT}}" in text
    assert PLACEHOLDER_RE.search(text)
    assert not EMAIL_RE.search(text)


@pytest.mark.parametrize("name", ["privacy.md", "terms.md"])
def test_owner_placeholders_are_marked_and_limited(name: str) -> None:
    body = page_body(name)

    assert set(PLACEHOLDER_RE.findall(body)) <= ALLOWED_PLACEHOLDERS
    assert "[OWNER: operator legal name]" in body
    # Any other square-bracket text would be an unmarked placeholder.
    assert re.findall(r"\[(?!OWNER: )[^\]]*\]", body) == []
    assert "<" not in body and ">" not in body


def test_terms_leave_refund_liability_and_law_to_the_owner() -> None:
    body = page_body("terms.md")

    for detail in ("refund policy", "liability cap", "governing law and courts"):
        assert f"[OWNER: {detail}]" in body


@pytest.mark.parametrize(
    "disclosure",
    [
        "OpenAI",
        "Crossref",
        "Stripe",
        "Google",
        "We do not save uploaded files or their text",
        "## Deleting your account",
        "with your email address replaced",
        "without cookies",
        "We do not use advertising cookies",
        "International transfers",
        "Our legal bases",
        "[OWNER: supervisory authority]",
    ],
)
def test_privacy_notice_covers_what_the_app_does(disclosure: str) -> None:
    assert disclosure in page_body("privacy.md")


def test_contact_email_defaults_to_empty() -> None:
    example = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")

    assert re.search(r"^CONTACT_EMAIL=$", example, flags=re.MULTILINE)
    assert isinstance(config.CONTACT_EMAIL, str)


@pytest.fixture
def app_test(tmp_path, monkeypatch):
    """Build an AppTest for app.py with a throwaway ledger and development sign-in."""
    import streamlit as st

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "DEV_MODE", True)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(config, "CONTACT_EMAIL", "")
    st.cache_resource.clear()
    st.cache_data.clear()

    def build():
        return testing.AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30)

    yield build
    st.cache_resource.clear()


def html_bodies(at) -> str:
    return "\n".join(element.proto.body for element in at.get("html"))


def markdown_text(at) -> str:
    return "\n".join(element.value for element in at.markdown)


def test_footer_links_to_legal_pages(app_test) -> None:
    at = app_test().run()

    assert not at.exception
    footer = html_bodies(at)
    assert 'href="?page=privacy"' in footer
    assert 'href="?page=terms"' in footer
    assert "mailto:" not in footer


def test_footer_shows_contact_address_when_set(app_test, monkeypatch) -> None:
    monkeypatch.setattr(config, "CONTACT_EMAIL", "support@example.com")
    at = app_test().run()

    assert not at.exception
    assert 'href="mailto:support@example.com"' in html_bodies(at)


@pytest.mark.parametrize(
    ("page", "heading"), [("privacy", "# Privacy notice"), ("terms", "# Terms of use")]
)
def test_legal_page_renders_with_back_link(app_test, page: str, heading: str) -> None:
    at = app_test()
    at.query_params["page"] = page
    at.run()

    assert not at.exception
    assert "Back to ScholarFix" in html_bodies(at)
    text = markdown_text(at)
    assert heading in text
    assert "{{CONTACT}}" not in text
    assert "<!--" not in text
    assert "You can contact us" not in text


def test_legal_page_includes_contact_address_when_set(app_test, monkeypatch) -> None:
    monkeypatch.setattr(config, "CONTACT_EMAIL", "support@example.com")
    at = app_test()
    at.query_params["page"] = "privacy"
    at.run()

    assert "You can contact us at support@example.com." in markdown_text(at)
