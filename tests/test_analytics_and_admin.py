"""Analytics counting, finding feedback, usage records, the admin figures and monitoring."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import analytics
from accounts.identity import hash_identity
from accounts.store import open_store
from admin.metrics import ALL_TIME, collect_metrics, is_admin, since_days
from analytics.monitoring import REDACTED, init_monitoring, scrub_breadcrumb, scrub_event

SALT = "unit-test-salt-0123456789"


@pytest.fixture
def store(tmp_path: Path):
    store = open_store(None, tmp_path / "analytics.db")
    analytics.configure(store, SALT, synchronous=True)
    yield store
    analytics.reset()


def events(store) -> list[tuple]:
    return store.query("SELECT event, user_hash, session_id, props FROM events ORDER BY id")


def test_track_stores_only_allowed_events_and_small_properties(store) -> None:
    analytics.track(
        "upload",
        file_type="pdf",
        pages=12,
        size_kb=830.5,
        filename="My secret paper.pdf",
        category="Notation",
    )
    analytics.track("upload", file_type="My secret paper.pdf")
    analytics.track("rewrite_ok", "Ada@Example.com", words=420, model="gpt-4o-mini",
                    error="The quick brown fox")
    analytics.track("manuscript_text", words=3)

    rows = events(store)
    assert [row[0] for row in rows] == ["upload", "upload", "rewrite_ok"]
    assert json.loads(rows[0][3]) == {
        "category": "notation", "file_type": "pdf", "pages": 12, "size_kb": 830.5
    }
    assert json.loads(rows[1][3]) == {}
    assert json.loads(rows[2][3]) == {"model": "gpt-4o-mini", "words": 420}
    assert rows[0][1] is None  # anonymous
    assert rows[2][1] == hash_identity("ada@example.com", SALT)
    stored = json.dumps(rows)
    assert "secret" not in stored and "ada@" not in stored.lower() and "fox" not in stored


def test_track_never_raises(store, monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise RuntimeError("database exploded with text: confidential")

    monkeypatch.setattr(store, "insert_event", broken)
    analytics.track("upload", file_type="pdf")  # no exception
    analytics.track("upload", **{"not a name": object()})


def test_nothing_is_recorded_before_configure(tmp_path: Path) -> None:
    analytics.reset()
    analytics.track("upload", file_type="pdf")
    store = open_store(None, tmp_path / "unconfigured.db")

    assert events(store) == []


def test_background_writes_do_not_block_and_can_be_flushed(tmp_path: Path) -> None:
    store = open_store(None, tmp_path / "async.db")
    analytics.configure(store, SALT)
    try:
        for _ in range(20):
            analytics.track("landing_view")
        assert analytics.flush(timeout=5)
        assert store.query("SELECT COUNT(*) FROM events") == [(20,)]
    finally:
        analytics.reset()


def test_finding_feedback_is_validated_and_counted(store) -> None:
    analytics.record_finding_feedback("a1b2c3d4e5f60718", "Journal requirements", "high", True,
                                      "ada@example.com")
    analytics.record_finding_feedback("a1b2c3d4e5f60718", "Clarity", "low", False)
    analytics.record_finding_feedback("Your sentence is too long", "Clarity", "low", True)
    analytics.record_finding_feedback("k1", "Clarity", "urgent", True)

    rows = store.query(
        "SELECT finding_key, category, severity, useful, user_hash FROM finding_feedback "
        "ORDER BY id"
    )
    assert rows == [
        ("a1b2c3d4e5f60718", "journal_requirements", "high", 1,
         hash_identity("ada@example.com", SALT)),
        ("a1b2c3d4e5f60718", "clarity", "low", 0, None),
    ]
    assert [row[0] for row in events(store)] == ["finding_feedback", "finding_feedback"]


def test_usage_is_recorded_and_failures_are_swallowed(store, monkeypatch) -> None:
    assert analytics.record_usage("Ada@Example.com", 420, "gpt-4o-mini", 900, 700, 1530) is True
    assert analytics.record_usage("", 1, "m", 1, 1, 1) is False
    assert store.query("SELECT email, words_charged, cost_micro_usd FROM usage") == [
        ("ada@example.com", 420, 1530)
    ]

    def broken(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(store, "record_usage", broken)
    assert analytics.record_usage("ada@example.com", 1, "m", 1, 1, 1) is False


def seed(store) -> None:
    ada, bob = hash_identity("ada@example.com", SALT), hash_identity("bob@example.com", SALT)
    with_dates = [
        ("upload", None, "s1", '{"file_type":"pdf"}'),
        ("upload", None, "s2", '{"file_type":"pdf"}'),
        ("upload", None, "s3", '{"file_type":"docx"}'),
        ("upload", None, "s4", '{"file_type":"tex"}'),
        ("extract_failed", None, "s2", '{"file_type":"pdf"}'),
        ("report_ok", None, "s1", "{}"),
        ("report_ok", None, "s3", "{}"),
        ("report_ok", None, "s4", "{}"),
        ("rewrite_attempt", ada, "s5", "{}"),
        ("rewrite_attempt", bob, "s6", "{}"),
        ("rewrite_ok", ada, "s5", "{}"),
        ("checkout_started", ada, "s5", "{}"),
        ("purchase_confirmed", ada, None, "{}"),
    ]
    for name, user, session, props in with_dates:
        store.insert_event(name, user, session, props)
    store.insert_event(
        "upload", None, "old", '{"file_type":"pdf"}', created_at="2020-01-01 00:00:00"
    )
    store.touch_account("ada@example.com")
    store.touch_account("bob@example.com")
    with store._connection() as connection:  # backdate Bob so he counts as returning
        connection.execute(
            "UPDATE accounts SET created_at = '2026-01-01 09:00:00' WHERE email = 'bob@example.com'"
        )
    store.credit_purchase("cs_1", "ada@example.com", "pack_small", 10_000, "Purchase", 900, "gbp")
    store.record_checkout_started("cs_2", "bob@example.com", "pack_small", 10_000)
    store.set_purchase_status("cs_2", "expired")
    store.record_usage("ada@example.com", 400, "gpt-4o", 1000, 800, 12_000)
    store.record_usage("ada@example.com", 600, "gpt-4o", 1500, 1200, 18_000)
    for useful in (True, True, False):
        store.insert_feedback("k1", "clarity", "low", useful, ada, None)
    store.insert_feedback("k2", "citations", "high", True, None, "s1")


def test_admin_metrics_answer_the_demand_questions(store) -> None:
    seed(store)

    metrics = collect_metrics(store, since_days(30))

    assert (metrics.registered_users, metrics.new_users, metrics.returning_users) == (2, 1, 1)
    assert metrics.successful_checks == 3
    assert metrics.count("upload") == 4  # the 2020 upload is outside the period
    assert metrics.upload_to_report == pytest.approx(0.75)
    assert metrics.report_to_rewrite_attempt == pytest.approx(2 / 3)
    assert metrics.attempt_to_purchase == pytest.approx(0.5)
    assert metrics.purchases_by_status == {"credited": 1, "expired": 1}
    assert metrics.revenue == {"GBP": (900, 1)}
    assert (metrics.rewrite_requests, metrics.rewrite_words, metrics.ai_cost_micro_usd) == (
        2, 1000, 30_000
    )
    assert metrics.cost_per_thousand_words_usd == pytest.approx(0.03)
    assert [(r.file_type, r.uploads, r.failures) for r in metrics.extraction] == [
        ("docx", 1, 0), ("pdf", 2, 1), ("tex", 1, 0)
    ]
    assert [(r.category, r.useful, r.not_useful) for r in metrics.feedback] == [
        ("citations", 1, 0), ("clarity", 2, 1)
    ]
    assert collect_metrics(store, ALL_TIME).count("upload") == 5


def test_admin_revenue_nets_refunds_by_currency(store) -> None:
    """ACC-15: refunds are their own figure and come off the revenue, per currency."""
    store.credit_purchase("cs_g1", "ada@example.com", "pack_small", 10_000, "Purchase", 900,
                          "gbp", payment_intent="pi_g1")
    store.credit_purchase("cs_g2", "bob@example.com", "pack_small", 10_000, "Purchase", 900,
                          "gbp", payment_intent="pi_g2")
    store.credit_purchase("cs_j1", "kei@example.com", "pack_small", 10_000, "Purchase", 1_200,
                          "jpy", payment_intent="pi_j1")
    store.record_refund("pi_g1", "ch_g1", 900, 300, False)
    store.record_refund("pi_j1", "ch_j1", 1_200, 1_200, True)

    metrics = collect_metrics(store, since_days(30))

    assert metrics.revenue == {"GBP": (1_800, 2), "JPY": (1_200, 1)}
    assert metrics.refunds == {"GBP": (300, 1), "JPY": (1_200, 1)}
    assert (metrics.net_revenue("GBP"), metrics.net_revenue("JPY")) == (1_500, 0)


def test_admin_amounts_are_formatted_by_currency() -> None:
    from admin.metrics import Metrics
    from admin.page import revenue_rows

    metrics = Metrics(since=ALL_TIME, revenue={"GBP": (1_800, 2), "JPY": (1_200, 1)},
                      refunds={"GBP": (300, 1), "USD": (500, 1)})

    assert revenue_rows(metrics) == [
        {"Currency": "GBP", "Revenue": "18.00 GBP", "Refunded": "3.00 GBP",
         "Net": "15.00 GBP", "Purchases": 2, "Refunds": 1},
        {"Currency": "JPY", "Revenue": "1,200 JPY", "Refunded": "0 JPY",
         "Net": "1,200 JPY", "Purchases": 1, "Refunds": 0},
        {"Currency": "USD", "Revenue": "0.00 USD", "Refunded": "5.00 USD",
         "Net": "-5.00 USD", "Purchases": 0, "Refunds": 1},
    ]


def test_admin_metrics_on_an_empty_database(store) -> None:
    metrics = collect_metrics(store)

    assert metrics.registered_users == 0
    assert metrics.upload_to_report is None
    assert metrics.cost_per_thousand_words_usd is None
    assert metrics.extraction == [] and metrics.feedback == []


def test_admin_list_is_checked_case_insensitively() -> None:
    admins = frozenset({"owner@example.com"})

    assert is_admin("Owner@Example.com", admins)
    assert not is_admin("someone@example.com", admins)
    assert not is_admin(None, admins)
    assert not is_admin("owner@example.com", frozenset())


# --- monitoring ------------------------------------------------------------------------


def sentry_event() -> dict:
    return {
        "message": "Could not read chapter3_confidential.pdf",
        "logentry": {
            "message": "File extraction failed for %s",
            "params": ["chapter3_confidential.pdf"],
            "formatted": "File extraction failed for chapter3_confidential.pdf",
        },
        "exception": {
            "values": [
                {
                    "type": "ValueError",
                    "value": "Sentence 'We show that the model' is too long",
                    "stacktrace": {
                        "frames": [
                            {"filename": "app.py", "function": "load_document", "lineno": 190,
                             "vars": {"raw_text": "We show that the model..."}}
                        ]
                    },
                }
            ]
        },
        "request": {
            "url": "https://app.example/?session_id=cs_1",
            "method": "POST",
            "data": "manuscript text",
            "cookies": {"_streamlit_user": "x"},
            "headers": {"Cookie": "x"},
            "query_string": "a=b",
        },
        "breadcrumbs": {"values": [{"category": "log", "message": "We show that", "data": {}}]},
        "extra": {"text": "manuscript"},
        "user": {"email": "ada@example.com"},
        "contexts": {"runtime": {"name": "CPython"}, "document": {"text": "manuscript"}},
    }


def test_scrubbed_events_keep_types_and_frames_only() -> None:
    event = scrub_event(sentry_event())
    flat = json.dumps(event)

    exception = event["exception"]["values"][0]
    assert exception["type"] == "ValueError" and exception["value"] == REDACTED
    assert exception["stacktrace"]["frames"][0]["function"] == "load_document"
    assert "vars" not in exception["stacktrace"]["frames"][0]
    assert event["logentry"] == {"message": "File extraction failed for %s"}
    assert event["request"] == {"url": "https://app.example/", "method": "POST"}
    assert event["contexts"] == {"runtime": {"name": "CPython"}}
    for fragment in ("confidential", "We show", "manuscript", "ada@", "cs_1"):
        assert fragment not in flat
    assert scrub_breadcrumb({"category": "http", "message": "GET /?x", "data": {"u": 1}}) == {
        "category": "http"
    }


def test_monitoring_is_off_without_a_dsn_or_the_sdk(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)

    assert init_monitoring("", "production", component="test-off") is False
    assert init_monitoring("https://key@o0.ingest.example/1", "production",
                           component="test-missing") is False


def test_monitoring_starts_sentry_without_personal_data(monkeypatch) -> None:
    calls: list[dict] = []
    tags: list[tuple] = []
    fake = SimpleNamespace(init=lambda **kwargs: calls.append(kwargs),
                           set_tag=lambda *args: tags.append(args))
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)

    assert init_monitoring("https://key@o0.ingest.example/1", "production",
                           component="test-on") is True
    assert init_monitoring("https://key@o0.ingest.example/1", "production",
                           component="test-on") is True  # once per process

    (options,) = calls
    assert options["send_default_pii"] is False
    assert options["include_local_variables"] is False
    assert options["max_request_body_size"] == "never"
    assert options["before_send"] is scrub_event
    assert options["environment"] == "production"
    assert tags == [("component", "test-on")]


def test_an_older_sdk_keeps_local_variables_out(monkeypatch) -> None:
    """ACC-14: the fallback for an SDK without some settings still sends no local variables."""
    calls: list[dict] = []

    def init(**kwargs):
        calls.append(kwargs)
        if "traces_sample_rate" in kwargs:
            raise TypeError("unexpected keyword argument 'traces_sample_rate'")

    monkeypatch.setitem(sys.modules, "sentry_sdk", SimpleNamespace(init=init, set_tag=print))

    assert init_monitoring("https://key@o0.ingest.example/1", "production",
                           component="test-older") is True
    assert len(calls) == 2
    assert calls[-1]["include_local_variables"] is False
    assert calls[-1]["send_default_pii"] is False and calls[-1]["before_send"] is scrub_event


def test_an_sdk_that_cannot_keep_local_variables_out_is_not_started(monkeypatch) -> None:
    calls: list[dict] = []

    def init(**kwargs):
        calls.append(kwargs)
        if "include_local_variables" in kwargs:
            raise TypeError("unexpected keyword argument 'include_local_variables'")

    monkeypatch.setitem(sys.modules, "sentry_sdk", SimpleNamespace(init=init, set_tag=print))

    assert init_monitoring("https://key@o0.ingest.example/1", "production",
                           component="test-oldest") is False
    assert all(call.get("include_local_variables") is False for call in calls)
