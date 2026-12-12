"""Sign-in hand-over, and the platform parts of the app: admin page, account deletion,
database outages and production start-up checks."""

from __future__ import annotations

from pathlib import Path

import pytest

import config
import handover
from accounts.store import DatabaseUnavailable, open_store
from handover import HandoverStore

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = PROJECT_ROOT / "assets" / "sample_manuscript.tex"
testing = pytest.importorskip("streamlit.testing.v1")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# --- the hand-over store ---------------------------------------------------------------


def test_stashed_document_can_be_claimed_once() -> None:
    store = HandoverStore()
    token = store.stash("paper.pdf", b"%PDF-1.7 data", "My paper")

    assert handover.valid_token(token)
    assert store.claim(token) == ("paper.pdf", b"%PDF-1.7 data", "My paper")
    assert store.claim(token) is None
    assert len(store) == 0


def test_stashed_documents_expire_after_fifteen_minutes() -> None:
    clock = Clock()
    store = HandoverStore(clock=clock)
    old = store.stash("a.tex", b"old")
    clock.now += 14 * 60
    fresh = store.stash("b.tex", b"fresh")
    clock.now += 61

    assert store.claim(old) is None
    assert len(store) == 1  # the stale entry was purged, the fresh one kept
    assert store.claim(fresh) == ("b.tex", b"fresh", None)


def test_size_caps_refuse_large_documents_and_evict_the_oldest() -> None:
    store = HandoverStore(max_bytes=10, max_total_bytes=25)

    assert store.stash("big.pdf", b"x" * 11) is None
    first = store.stash("1.tex", b"a" * 10)
    second = store.stash("2.tex", b"b" * 10)
    third = store.stash("3.tex", b"c" * 10)

    assert store.total_bytes <= 25
    assert store.claim(first) is None  # evicted to make room
    assert store.claim(second) and store.claim(third)


@pytest.mark.parametrize(
    "token", [None, "", "short", "x" * 100, "../../etc/passwd" + "a" * 30, 123, "a b" * 20]
)
def test_malformed_tokens_are_refused(token) -> None:
    store = HandoverStore()
    store.stash("a.tex", b"data")

    assert store.claim(token) is None
    assert handover.token_from_cookies({handover.COOKIE_NAME: token} if token else {}) is None


def test_empty_or_nameless_documents_are_not_stashed() -> None:
    store = HandoverStore()

    assert store.stash("", b"data") is None
    assert store.stash("a.tex", b"") is None


def test_cookie_scripts_hold_only_the_token() -> None:
    token = handover.stash("paper.tex", b"\\section{Secret results}", "Secret title")
    try:
        script = handover.set_cookie_script(token)
        assert f"{handover.COOKIE_NAME}={token}" in script
        assert "Max-Age=900" in script and "SameSite=Lax" in script and "Path=/" in script
        assert "Secret" not in script and "paper" not in script
        assert "Max-Age=0" in handover.clear_cookie_script()
        assert handover.token_from_cookies({handover.COOKIE_NAME: token}) == token
        with pytest.raises(ValueError):
            handover.set_cookie_script("<script>alert(1)</script>")
    finally:
        handover.claim(token)


def test_nothing_is_written_to_disk(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    token = handover.stash("paper.pdf", b"bytes", None)
    handover.claim(token)

    assert list(tmp_path.iterdir()) == []


# --- the app ---------------------------------------------------------------------------


@pytest.fixture
def app_test(tmp_path, monkeypatch):
    """AppTest for app.py with a throwaway ledger and development sign-in."""
    import streamlit as st

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ledger.db")
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "DEV_MODE", True)
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "")
    monkeypatch.setattr(config, "ADMIN_EMAILS", frozenset())
    st.cache_resource.clear()
    st.cache_data.clear()

    def build():
        return testing.AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30)

    yield build
    st.cache_resource.clear()


def all_text(at) -> str:
    parts = [element.value for element in at.markdown]
    parts += [element.proto.body for element in at.get("html")]
    parts += [str(element.value) for element in at.error]
    parts += [str(element.value) for element in at.caption]
    return "\n".join(parts)


def test_document_comes_back_after_sign_in(app_test, monkeypatch) -> None:
    token = handover.stash(SAMPLE.name, SAMPLE.read_bytes(), "Sample paper")
    monkeypatch.setattr(handover, "token_from_cookies", lambda _cookies: token)

    at = app_test().run()

    assert not at.exception
    assert at.session_state["file_name"] == "Sample paper"
    assert at.session_state["raw_text"]
    assert "Max-Age=0" in all_text(at)  # the cookie is cleared
    assert handover.claim(token) is None  # and the copy is gone


def test_expired_hand_over_leaves_the_landing_page(app_test, monkeypatch) -> None:
    monkeypatch.setattr(handover, "token_from_cookies", lambda _cookies: "A" * 43)

    at = app_test().run()

    assert not at.exception
    assert not at.session_state["raw_text"]


def test_admin_page_is_hidden_from_everyone_not_listed(app_test) -> None:
    at = app_test()
    at.query_params["page"] = "admin"
    at.run()

    assert not at.exception
    assert "does not exist" in all_text(at)
    assert "ScholarFix admin" not in [title.value for title in at.title]


def test_admin_page_shows_figures_to_listed_admins(app_test, monkeypatch) -> None:
    monkeypatch.setattr(config, "ADMIN_EMAILS", frozenset({"dev@localhost"}))
    at = app_test()
    at.query_params["page"] = "admin"
    at.run()

    assert not at.exception
    assert [title.value for title in at.title] == ["ScholarFix admin"]
    labels = [metric.label for metric in at.metric]
    for label in ("Registered users", "Successful checks", "Upload to report",
                  "Purchases credited", "AI cost"):
        assert label in labels
    assert dict(zip(labels, [m.value for m in at.metric], strict=True))["Registered users"] == "1"


def test_account_can_be_deleted_after_confirmation(app_test, tmp_path) -> None:
    at = app_test().run()
    store = open_store(None, tmp_path / "ledger.db")
    assert store.balance("dev@localhost") == 1000  # the trial, granted on first visit

    at.toggle(key="delete_account_open").set_value(True).run()
    delete = next(b for b in at.button if b.label == "Delete my account permanently")
    assert delete.disabled
    at.text_input(key="delete_account_confirm").input("delete").run()
    next(b for b in at.button if b.label == "Delete my account permanently").click().run()

    assert not at.exception
    assert "development account has been deleted" in "\n".join(s.value for s in at.success)
    assert store.balance("dev@localhost") == 0
    assert store.query("SELECT COUNT(*) FROM accounts") == [(0,)]


def test_a_deleted_account_gets_no_second_trial(app_test, tmp_path) -> None:
    """SEC-11: deleting the account and coming back gives no new free words."""
    at = app_test().run()
    store = open_store(None, tmp_path / "ledger.db")
    assert store.balance("dev@localhost") == 1000

    at.toggle(key="delete_account_open").set_value(True).run()
    at.text_input(key="delete_account_confirm").input("delete").run()
    next(b for b in at.button if b.label == "Delete my account permanently").click().run()
    at.run()  # the next page: the account is recorded afresh

    assert not at.exception
    assert store.query("SELECT COUNT(*) FROM accounts") == [(1,)]
    assert store.balance("dev@localhost") == 0
    assert store.query("SELECT COUNT(*) FROM trial_grants") == [(1,)]


def test_free_checks_keep_working_when_the_database_is_down(app_test, monkeypatch) -> None:
    import accounts.store

    def unavailable(*_args, **_kwargs):
        raise DatabaseUnavailable()

    monkeypatch.setattr(accounts.store, "open_store", unavailable)
    at = app_test().run()

    assert not at.exception
    assert "cannot be reached just now" in "\n".join(w.value for w in at.warning)
    assert at.get("file_uploader")

    next(b for b in at.button if b.label == "Try the sample paper").click().run()

    assert not at.exception
    assert at.session_state["file_name"] == "Sample paper"


def test_production_stops_with_a_clear_message_when_settings_are_missing(
    app_test, monkeypatch
) -> None:
    for name in ("DATABASE_URL", "ANALYTICS_SALT", "OPENAI_API_KEY", "STRIPE_SECRET_KEY",
                 "APP_BASE_URL", "REDPEN_DEV_MODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_s3cretvalue")
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "DEV_MODE", False)

    at = app_test().run()

    assert not at.exception
    message = "\n".join(str(e.value) for e in at.error)
    assert "cannot start" in message
    for setting in ("DATABASE_URL", "ANALYTICS_SALT", "APP_BASE_URL", "STRIPE_SECRET_KEY"):
        assert setting in message
    assert "s3cretvalue" not in message
    assert not at.get("file_uploader")  # stopped before the landing page


def test_production_refuses_a_placeholder_cookie_secret(app_test, monkeypatch) -> None:
    """SEC-10: the start-up check reads [auth] cookie_secret and never shows it."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr(config, "APP_ENV", "production")
    monkeypatch.setattr(config, "IS_PRODUCTION", True)
    monkeypatch.setattr(config, "DEV_MODE", False)

    at = app_test()
    at.secrets["auth"] = {
        "redirect_uri": "https://scholarfix.example/oauth2callback",
        "cookie_secret": "REPLACE_WITH_A_LONG_RANDOM_STRING",
        "client_id": "id",
        "client_secret": "s3cret",
        "server_metadata_url": "https://accounts.example/.well-known/openid-configuration",
    }
    at.run()

    assert not at.exception
    message = "\n".join(str(e.value) for e in at.error)
    assert "cannot start" in message and "cookie_secret" in message
    assert "REPLACE_WITH_A_LONG_RANDOM_STRING" not in message
    assert not at.get("file_uploader")
