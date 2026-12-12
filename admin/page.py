"""The admin page at ``?page=admin``, for signed-in emails listed in ADMIN_EMAILS."""

from __future__ import annotations

import streamlit as st

from accounts.store import AccountStore, DatabaseUnavailable
from admin.metrics import Metrics, collect_metrics, since_days
from billing.stripe_gateway import format_amount

PERIODS = {"Last 7 days": 7, "Last 30 days": 30, "Last 90 days": 90, "All time": None}
NOT_FOUND = "This page does not exist. Go back to the [home page](./)."


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def revenue_rows(metrics: Metrics) -> list[dict]:
    """One row per currency: revenue, refunds and the net, each in that currency's units."""
    rows = []
    for currency in sorted(set(metrics.revenue) | set(metrics.refunds)):
        paid, purchases = metrics.revenue.get(currency, (0, 0))
        refunded, refunds = metrics.refunds.get(currency, (0, 0))
        rows.append({
            "Currency": currency,
            "Revenue": format_amount(paid, currency),
            "Refunded": format_amount(refunded, currency),
            "Net": format_amount(metrics.net_revenue(currency), currency),
            "Purchases": purchases,
            "Refunds": refunds,
        })
    return rows


def render_metrics(metrics: Metrics) -> None:
    """Lay out one period's figures."""
    st.subheader("Users")
    columns = st.columns(3)
    columns[0].metric("Registered users", f"{metrics.registered_users:,}")
    columns[1].metric("New in period", f"{metrics.new_users:,}")
    columns[2].metric("Returning (seen on a later day)", f"{metrics.returning_users:,}")

    st.subheader("Checks and conversion")
    columns = st.columns(4)
    columns[0].metric("Successful checks", f"{metrics.successful_checks:,}")
    columns[1].metric("Upload to report", _percent(metrics.upload_to_report))
    columns[2].metric("Report to rewrite attempt", _percent(metrics.report_to_rewrite_attempt))
    columns[3].metric("Rewriting users who bought", _percent(metrics.attempt_to_purchase))
    st.caption(
        "Upload to report and report to rewrite attempt compare event counts. The last figure "
        "compares signed-in users who tried a rewrite with those who bought words."
    )

    st.subheader("Purchases and revenue")
    statuses = metrics.purchases_by_status
    columns = st.columns(3)
    columns[0].metric("Purchases credited", f"{statuses.get('credited', 0):,}")
    columns[1].metric("Checkouts started", f"{metrics.count('checkout_started'):,}")
    lapsed = statuses.get("expired", 0) + statuses.get("failed", 0)
    columns[2].metric("Expired or failed", f"{lapsed:,}")
    if metrics.revenue or metrics.refunds:
        st.dataframe(revenue_rows(metrics), hide_index=True)
        st.caption(
            "Revenue is what customers paid for purchases credited in the period. Refunded is "
            "what was refunded in the period, whenever the purchase was made. Net is the "
            "difference, before Stripe's fees."
        )
    else:
        st.caption("No credited purchases or refunds in this period.")

    st.subheader("Rewrites and AI cost")
    columns = st.columns(4)
    columns[0].metric("Rewrite requests", f"{metrics.rewrite_requests:,}")
    columns[1].metric("Words rewritten", f"{metrics.rewrite_words:,}")
    columns[2].metric("AI cost", f"${metrics.ai_cost_micro_usd / 1_000_000:,.2f}")
    per_thousand = metrics.cost_per_thousand_words_usd
    columns[3].metric(
        "Cost per 1,000 words", "n/a" if per_thousand is None else f"${per_thousand:,.4f}"
    )
    st.caption(
        f"{metrics.input_tokens:,} input and {metrics.output_tokens:,} output tokens. "
        f"Rewrite attempts {metrics.count('rewrite_attempt'):,}, succeeded "
        f"{metrics.count('rewrite_ok'):,}, failed {metrics.count('rewrite_failed'):,}."
    )

    st.subheader("Extraction failures by file type")
    if metrics.extraction:
        st.dataframe(
            [
                {
                    "File type": row.file_type,
                    "Uploads": row.uploads,
                    "Failures": row.failures,
                    "Failure rate": _percent(
                        row.failures / row.uploads if row.uploads else None
                    ),
                }
                for row in metrics.extraction
            ],
            hide_index=True,
        )
    else:
        st.caption("No uploads recorded in this period.")

    st.subheader("Finding usefulness by category")
    if metrics.feedback:
        st.dataframe(
            [
                {
                    "Category": row.category,
                    "Useful": row.useful,
                    "Not useful": row.not_useful,
                    "Share useful": _percent(
                        row.useful / (row.useful + row.not_useful)
                        if row.useful + row.not_useful
                        else None
                    ),
                }
                for row in metrics.feedback
            ],
            hide_index=True,
        )
    else:
        st.caption("No feedback on findings in this period.")


def render_admin_page(store_factory, allowed: bool) -> None:
    """Render the dashboard, or a not-found message for anyone not on the admin list.

    ``store_factory`` returns the ``AccountStore``; it may raise ``DatabaseUnavailable``.
    """
    if not allowed:
        st.markdown(NOT_FOUND)
        return
    st.title("ScholarFix admin")
    st.markdown('<a href="./" target="_self">Back to the app</a>', unsafe_allow_html=True)
    period = st.radio("Period", list(PERIODS), horizontal=True, index=1)
    try:
        store: AccountStore = store_factory()
        metrics = collect_metrics(store, since_days(PERIODS[period]))
    except DatabaseUnavailable:
        st.error("The database is not available just now, so there are no figures to show.")
        return
    st.caption(f"Database: {store.backend}. Times are UTC. Counts include only events "
               "recorded since analytics was added.")
    render_metrics(metrics)
