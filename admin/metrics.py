"""Figures for the admin page, read from the accounts database.

Every query is plain SQL that SQLite and PostgreSQL both accept. Timestamps are stored as
``YYYY-MM-DD HH:MM:SS`` text in UTC, so a period is a string comparison.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from accounts.store import AccountStore

ALL_TIME = "0000-00-00 00:00:00"
FUNNEL_EVENTS = (
    "landing_view",
    "upload",
    "report_ok",
    "extract_failed",
    "rewrite_attempt",
    "rewrite_ok",
    "rewrite_failed",
    "checkout_started",
    "purchase_confirmed",
    "sign_in",
    "account_deleted",
    "finding_feedback",
)


def since_days(days: int | None, now: datetime | None = None) -> str:
    """The start of a period of ``days`` days ending now, or the beginning of time."""
    if not days:
        return ALL_TIME
    start = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    return start.strftime("%Y-%m-%d %H:%M:%S")


def ratio(numerator: int, denominator: int) -> float | None:
    """``numerator / denominator``, or ``None`` when there is nothing to divide by."""
    return numerator / denominator if denominator else None


@dataclass(frozen=True)
class FileTypeRow:
    file_type: str
    uploads: int
    failures: int


@dataclass(frozen=True)
class FeedbackRow:
    category: str
    useful: int
    not_useful: int


@dataclass
class Metrics:
    """What the admin page shows for one period."""

    since: str
    registered_users: int = 0
    new_users: int = 0
    returning_users: int = 0
    events: dict[str, int] = field(default_factory=dict)
    users_by_event: dict[str, int] = field(default_factory=dict)
    purchases_by_status: dict[str, int] = field(default_factory=dict)
    # currency: (amount in the smallest unit, number of purchases). Revenue is what was paid
    # for purchases credited in the period; refunds are those made in the period.
    revenue: dict[str, tuple[int, int]] = field(default_factory=dict)
    refunds: dict[str, tuple[int, int]] = field(default_factory=dict)
    rewrite_requests: int = 0
    rewrite_words: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    ai_cost_micro_usd: int = 0
    extraction: list[FileTypeRow] = field(default_factory=list)
    feedback: list[FeedbackRow] = field(default_factory=list)

    def count(self, event: str) -> int:
        return self.events.get(event, 0)

    def net_revenue(self, currency: str) -> int:
        """Revenue less refunds in one currency, in its smallest unit (before Stripe fees)."""
        return self.revenue.get(currency, (0, 0))[0] - self.refunds.get(currency, (0, 0))[0]

    @property
    def successful_checks(self) -> int:
        return self.count("report_ok")

    @property
    def upload_to_report(self) -> float | None:
        return ratio(self.count("report_ok"), self.count("upload"))

    @property
    def report_to_rewrite_attempt(self) -> float | None:
        return ratio(self.count("rewrite_attempt"), self.count("report_ok"))

    @property
    def attempt_to_purchase(self) -> float | None:
        """Share of users who tried a rewrite and also bought words in the period."""
        return ratio(
            self.users_by_event.get("purchase_confirmed", 0),
            self.users_by_event.get("rewrite_attempt", 0),
        )

    @property
    def cost_per_thousand_words_usd(self) -> float | None:
        if not self.rewrite_words:
            return None
        return self.ai_cost_micro_usd / 1_000_000 / self.rewrite_words * 1000


def _scalar(store: AccountStore, statement: str, params: tuple = ()) -> int:
    rows = store.query(statement, params)
    return int(rows[0][0] or 0) if rows else 0


def collect_metrics(store: AccountStore, since: str = ALL_TIME) -> Metrics:
    """Read every figure for the period starting at ``since``."""
    metrics = Metrics(since=since)
    metrics.registered_users = _scalar(store, "SELECT COUNT(*) FROM accounts")
    metrics.new_users = _scalar(
        store, "SELECT COUNT(*) FROM accounts WHERE created_at >= ?", (since,)
    )
    # Returning: seen on a later day than the day the account was created.
    metrics.returning_users = _scalar(
        store,
        "SELECT COUNT(*) FROM accounts WHERE last_seen_at >= ? "
        "AND substr(last_seen_at, 1, 10) > substr(created_at, 1, 10)",
        (since,),
    )

    for event, count in store.query(
        "SELECT event, COUNT(*) FROM events WHERE created_at >= ? GROUP BY event", (since,)
    ):
        metrics.events[str(event)] = int(count)
    for event, count in store.query(
        "SELECT event, COUNT(DISTINCT user_hash) FROM events "
        "WHERE created_at >= ? AND user_hash IS NOT NULL GROUP BY event",
        (since,),
    ):
        metrics.users_by_event[str(event)] = int(count)

    for status, count in store.query(
        "SELECT status, COUNT(*) FROM purchases WHERE created_at >= ? GROUP BY status", (since,)
    ):
        metrics.purchases_by_status[str(status)] = int(count)
    for currency, total, count in store.query(
        "SELECT currency, COALESCE(SUM(amount_total), 0), COUNT(*) FROM purchases "
        "WHERE status = 'credited' AND credited_at >= ? GROUP BY currency",
        (since,),
    ):
        metrics.revenue[str(currency or "unknown").upper()] = (int(total), int(count))
    for currency, total, count in store.query(
        "SELECT currency, COALESCE(SUM(refunded_amount), 0), COUNT(*) FROM purchases "
        "WHERE refunded_amount > 0 AND refunded_at >= ? GROUP BY currency",
        (since,),
    ):
        metrics.refunds[str(currency or "unknown").upper()] = (int(total), int(count))

    usage = store.query(
        "SELECT COUNT(*), COALESCE(SUM(words_charged), 0), COALESCE(SUM(input_tokens), 0), "
        "COALESCE(SUM(output_tokens), 0), COALESCE(SUM(cost_micro_usd), 0) FROM usage "
        "WHERE created_at >= ?",
        (since,),
    )
    if usage:
        (metrics.rewrite_requests, metrics.rewrite_words, metrics.input_tokens,
         metrics.output_tokens, metrics.ai_cost_micro_usd) = (int(v or 0) for v in usage[0])

    uploads: dict[str, int] = {}
    failures: dict[str, int] = {}
    for event, props in store.query(
        "SELECT event, props FROM events WHERE event IN ('upload', 'extract_failed') "
        "AND created_at >= ?",
        (since,),
    ):
        try:
            file_type = str(json.loads(props or "{}").get("file_type") or "unknown")
        except (ValueError, AttributeError):
            file_type = "unknown"
        target = uploads if event == "upload" else failures
        target[file_type] = target.get(file_type, 0) + 1
    metrics.extraction = [
        FileTypeRow(file_type, uploads.get(file_type, 0), failures.get(file_type, 0))
        for file_type in sorted(set(uploads) | set(failures))
    ]

    metrics.feedback = [
        FeedbackRow(str(category), int(useful or 0), int(total) - int(useful or 0))
        for category, useful, total in store.query(
            "SELECT category, SUM(useful), COUNT(*) FROM finding_feedback "
            "WHERE created_at >= ? GROUP BY category ORDER BY category",
            (since,),
        )
    ]
    return metrics


def is_admin(email: str | None, admin_emails) -> bool:
    """Whether a signed-in email is on the admin list."""
    return bool(email) and email.strip().lower() in {a.strip().lower() for a in admin_emails}
