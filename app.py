"""ScholarFix Streamlit application."""

from __future__ import annotations

import base64
import difflib
import hashlib
import logging
import re
import time
from datetime import datetime
from html import escape
from pathlib import Path

import streamlit as st

import analytics
import handover
from accounts.auth import auth_configured, auth_cookie_secret, identity_email, signed_in
from accounts.store import (
    AccountStore,
    DatabaseUnavailable,
    InsufficientBalance,
    Reservation,
    open_store,
)
from admin.metrics import is_admin
from admin.page import render_admin_page
from analytics.monitoring import init_monitoring
from billing.plans import load_plans
from billing.service import settle_checkouts, start_checkout, valid_session_id
from billing.stripe_gateway import BillingError, StripeGateway
from config import (
    ADMIN_EMAILS,
    ANALYTICS_SALT,
    APP_BASE_URL,
    APP_ENV,
    APP_NAME,
    ASSETS_DIR,
    CONTACT_EMAIL,
    DATABASE_CONNECT_TIMEOUT,
    DATABASE_URL,
    DB_PATH,
    DEV_MODE,
    FREE_TRIAL_WORDS,
    IS_PRODUCTION,
    MAX_DOCX_UNPACKED_BYTES,
    MAX_EXTRACTED_CHARS,
    MAX_LATEX_BYTES,
    MAX_PDF_PAGES,
    OPENAI_MODEL,
    REFERENCE_CHECKS_PER_HOUR,
    REWRITE_MAX_WORDS_PER_REQUEST,
    SENTRY_DSN,
    STRIPE_PRICE_IDS,
    STRIPE_SECRET_KEY,
    startup_problems,
)
from feedback.ai_suggestions import RewriteError
from feedback.citation_checker import analyse_citations, split_reference_list
from feedback.findings import (
    CONFIDENCE_LABELS,
    SEVERITIES,
    SEVERITY_LABELS,
    build_findings,
    count_by_severity,
)
from feedback.journal_checker import (
    CITATION_STYLES,
    SECTION_PATTERNS,
    JournalRequirements,
    journal_findings,
    load_profiles,
    manuscript_facts,
)
from feedback.math_checker import check_math_definitions
from feedback.reference_checker import CONFIRMED as REFERENCE_CONFIRMED
from feedback.reference_checker import ERROR as REFERENCE_ERROR
from feedback.reference_checker import (
    MAX_REFERENCES,
    collect_references,
    reference_findings,
    verify_references,
)
from feedback.rewrite import (
    RewriteItem,
    final_text,
    limit_passages,
    plan_latex_passages,
    plan_passages,
    rewrite_passages,
    rewrite_usage,
    words_needed,
    words_to_charge,
)
from parsers import DocumentTooLarge, extract_document_with_quality
from parsers.quality import ExtractionQuality
from parsers.text_cleanup import decode_text
from reports.docx_generator import generate_tracked_changes_docx
from reports.pdf_generator import generate_clean_rewrite_pdf, generate_report_pdf
from reports.report_generator import generate_markdown_report
from utils.diff_utils import diff_highlight
from utils.sections import latex_body, latex_sections, list_sections
from utils.text_metrics import readability_metrics

LOGGER = logging.getLogger(__name__)

# Most text one rewrite request may cover: about six pages.
REWRITE_MAX_CHARS = 20_000
WHOLE_DOCUMENT = "Whole document"
USE_REWRITE = "Use the rewrite"
KEEP_ORIGINAL = "Keep my text"
SAMPLE_PATH = ASSETS_DIR / "sample_manuscript.tex"
SAMPLE_NAME = "Sample paper"
JOURNAL_PROFILES_PATH = ASSETS_DIR / "journal_profiles.json"
BILLING_PLANS_PATH = ASSETS_DIR / "billing_plans.json"
DEV_EMAIL = "dev@localhost"
SIGN_IN_UNAVAILABLE = "Sign-in is not available yet. Please try again later."
LEGAL_DIR = ASSETS_DIR / "legal"
# Query-parameter value -> (title, Markdown file).
LEGAL_PAGES = {
    "privacy": ("Privacy notice", "privacy.md"),
    "terms": ("Terms of use", "terms.md"),
}
CONTACT_MARKER = "{{CONTACT}}"

# Limits on what is read from an upload. Streamlit refuses files over 25 MB itself; the check
# here also covers a file that arrives some other way. The parsers apply the limits on what a
# file may unpack to (parsers/limits.py, set in config).
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MIN_DOCUMENT_WORDS = 20
MAX_DOCUMENT_CHARS = MAX_EXTRACTED_CHARS
# Upload problem for each limit a parser can report (DocumentTooLarge.kind).
TOO_LARGE_PROBLEMS = {
    "pages": "too_many_pages",
    "page": "page_too_complex",
    "text": "too_long",
    "archive": "unpacks_too_large",
}
# File types analytics may name; anything else is counted as "other".
UPLOAD_TYPES = frozenset({"pdf", "docx", "tex"})

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# What to tell the author when a service the app relies on does not respond.
SERVICE_MESSAGES = {
    "crossref": (
        "We could not reach Crossref just now, so the references were not checked online. "
        "Your report is unchanged. Try again in a minute; it does not stop you using the rest "
        "of the report."
    ),
    "rewrite": (
        "Rewriting is not available just now, so no rewrite was made. Check your balance in "
        "the account menu before you try again in a few minutes. The report and its downloads "
        "still work."
    ),
    "accounts": (
        "We could not reach the account service, so your word balance is not available. "
        "Try again in a minute. The report and its downloads do not need an account."
    ),
}

STEPS = ["Report", "Improve", "Export"]
STEP_LABELS = {
    "Report": "Read the report",
    "Improve": "Improve the writing",
    "Export": "Download",
}
# A sentence from the sample paper and a rewrite of it, used to show signed-out visitors
# how suggested changes are marked. The rewrite was written for this example.
EXAMPLE_ORIGINAL = (
    "Although box models have been used for decades to describe estuarine exchange because "
    "they are simple to calibrate and cheap to run, their parameters are rarely reported with "
    "uncertainties, which makes it difficult to compare results between sites."
)
EXAMPLE_REWRITE = (
    "Box models have described estuarine exchange for decades because they are simple to "
    "calibrate and cheap to run. Their parameters, however, are rarely reported with "
    "uncertainties, so results from different sites are hard to compare."
)

# Customer-facing labels mapped to what the rewrite helper needs.
REWRITE_AUDIENCES = {
    "Specialists in my field": "specialists in the field",
    "Researchers in other fields": "researchers from neighbouring fields",
    "A general academic reader": "a general academic reader",
}
REWRITE_AMOUNTS = {
    "Light": (0.2, "Correct grammar and word choice only; keep the sentence structure."),
    "Moderate": (0.4, "Also restructure sentences that are long or hard to follow."),
    "Substantial": (0.6, "Restructure sentences and reorder them within paragraphs for flow."),
}
REWRITE_UNAVAILABLE = (
    "Rewriting is temporarily unavailable. No words have been used. Please try again later."
)
REWRITE_FAILED = (
    "We could not produce a rewrite just now. No words have been used. "
    "Please try again in a moment."
)
RESERVED_NOT_RETURNED = (
    "The words set aside for this rewrite could not be returned to your balance just now. "
    "We will try again while this page is open."
)
# Failures of the service rather than of a rewrite's checks (see feedback.rewrite.REASONS).
REWRITE_SERVICE_FAILURES = {"unavailable", "service", "stopped", "request", "unexpected"}

st.set_page_config(
    page_title=APP_NAME,
    page_icon=str(ASSETS_DIR / "favicon.png"),
    layout="wide",
    initial_sidebar_state="collapsed",
)


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


def init_session_state() -> None:
    """Initialise Streamlit session state keys."""
    defaults = {
        "file_name": None,
        "file_type": "",
        "source_document": None,
        "failed_upload": None,
        "finding_feedback": {},
        "raw_text": "",
        "check_text": "",
        "extraction_quality": None,
        "source_kind": "",
        "math_issues": [],
        "findings": [],
        "citation_summary": [],
        "bib_name": None,
        "bib_text": "",
        "reference_results": [],
        "journal_requirements": None,
        "is_latex": False,
        "rewrite_items": [],
        "rewrite_accepted": [],
        "rewrite_section": "",
        "rewrite_note": "",
        "rewrite_run": 0,
        "last_step": STEPS[0],
        "open_tool": None,
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def refresh_findings() -> None:
    """Recompute the findings from the document and every check that has been run."""
    state = st.session_state
    report = analyse_citations(state.check_text, state.bib_text)
    summary = list(report.summary)
    extra = []

    if state.reference_results:
        lines, findings = reference_findings(state.reference_results)
        summary.extend(lines)
        extra.extend(findings)

    requirements = JournalRequirements.from_dict(state.journal_requirements or {})
    if state.journal_requirements:
        facts = manuscript_facts(
            state.raw_text, report, source=state.check_text if state.is_latex else ""
        )
        lines, findings = journal_findings(requirements, facts)
        summary.extend(lines)
        extra.extend(findings)

    state.citation_summary = summary
    stored_quality = state.get("extraction_quality")
    state.findings = build_findings(
        state.raw_text,
        report,
        state.math_issues,
        extra=extra,
        check_abstract_length=not (state.journal_requirements and requirements.abstract_words),
        quality=ExtractionQuality.from_dict(stored_quality) if stored_quality else None,
        check_text=state.check_text,
        source_kind=state.get("source_kind") or None,
        bib_text=state.bib_text,
    )


# Characters that Markdown or Streamlit's Markdown gives a meaning: emphasis, code, links and
# images, HTML and autolinks, headings, lists, tables, strikethrough, LaTeX, and the
# :colour[...] and :emoji: directives.
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+!|~$:])")


def md_text(value: object) -> str:
    """``value`` as literal text inside Markdown (st.write, st.markdown, st.error, labels).

    A backslash goes before each special character, so a file name, .bib key or email
    address cannot add a link, a remote image, colour or LaTeX to the page (SEC-12). Full
    stops and hyphens are left alone so names read normally; line breaks become spaces.
    """
    text = " ".join(str(value).splitlines())
    return _MARKDOWN_SPECIAL.sub(r"\\\1", text)


def upload_problem(kind: str, name: str, detail: int = 0) -> tuple[str, str]:
    """What to tell the author when a file cannot be checked: ``(level, message)``.

    Each message says what happened and what to do next. The message is Markdown, with the
    file name escaped.
    """
    name = md_text(name)
    if kind == "too_large":
        return "error", (
            f"{name} is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB, which is more than "
            "we can read. Save a smaller copy, for example without the figures, or upload one "
            "chapter at a time."
        )
    if kind == "too_long":
        size = (
            f"holds about {detail:,} words, which is more than we can check in one go"
            if detail
            else "is longer than we can check in one go"
        )
        return "error", f"{name} {size}. Upload one chapter or section at a time."
    if kind == "too_many_pages":
        return "error", (
            f"{name} has {detail:,} pages, and we read up to {MAX_PDF_PAGES:,} at a time. "
            "Upload one chapter or section at a time."
        )
    if kind == "page_too_complex":
        return "error", (
            f"One page of {name} holds far more drawing data than a page of text and figures "
            "needs, so we stopped reading the file. A very detailed figure or a damaged file "
            "usually causes this. Upload the Word or LaTeX version, or save the PDF again with "
            "simpler figures."
        )
    if kind == "unpacks_too_large":
        return "error", (
            f"{name} unpacks to more than {MAX_DOCX_UNPACKED_BYTES // (1024 * 1024)} MB, which "
            "is more than we can read. A Word file is compressed, and this one holds far more "
            "than its size suggests, usually in large pictures or embedded files. Save a copy "
            "without them, or upload one chapter at a time."
        )
    if kind == "scanned":
        return "warning", (
            f"We found no text in {name}. A PDF made from scanned pages holds only pictures of "
            "text, which we cannot read. Upload the Word or LaTeX version, or run the scan "
            "through text recognition (OCR) first."
        )
    if kind == "empty":
        return "warning", (
            f"We found no text in {name}. Check that you chose the right file, and that the "
            "text is in the body of the document and not in images or text boxes."
        )
    if kind == "short":
        return "warning", (
            f"We found only {detail} words in {name}, too few to check. If this is part of a "
            "longer document, upload the whole manuscript."
        )
    return "error", (
        f"We could not open {name}. The file may be damaged, password-protected or saved in "
        "a different format from its extension. Check that it opens on your computer, then "
        "try again, or upload a Word or LaTeX version."
    )


def show_upload_problem(kind: str, name: str, detail: int = 0) -> None:
    """Show :func:`upload_problem` as an error or a warning."""
    level, message = upload_problem(kind, name, detail)
    (st.error if level == "error" else st.warning)(message)


def load_document(name: str, data: bytes, label: str | None = None) -> bool:
    """Extract and check a document. Returns ``False`` if it could not be read."""
    failed = st.session_state.failed_upload
    if failed and failed[0] == (name, len(data)):
        # The same file is still in the uploader; say the same thing without reading it again.
        show_upload_problem(*failed[1:])
        return False

    suffix = Path(name).suffix.lower().lstrip(".")
    if label == SAMPLE_NAME:
        file_type = "sample"
    else:
        file_type = suffix if suffix in UPLOAD_TYPES else "other"
    analytics.track("upload", current_email(), file_type=file_type, size_kb=len(data) // 1024)

    def fail(kind: str, detail: int = 0) -> bool:
        st.session_state.failed_upload = ((name, len(data)), kind, name, detail)
        analytics.track("extract_failed", current_email(), file_type=file_type, error=kind)
        show_upload_problem(kind, name, detail)
        return False

    if len(data) > MAX_UPLOAD_BYTES:
        return fail("too_large")

    problem: tuple[str, int] | None = None
    holder = st.empty()
    # Outside a running app (bare mode, as in tests) the status container is None.
    with holder.status(f"Reading {md_text(label or name)}", expanded=True) as status:
        st.write("Extracting the text...")
        document = None
        try:
            document = extract_document_with_quality(name, data)
            raw_text, check_text = document.raw_text, document.check_text
        except DocumentTooLarge as exc:
            LOGGER.info("Upload over the %s limit (%s)", exc.kind, Path(name).suffix.lower())
            raw_text = check_text = ""
            pages = exc.actual or 0 if exc.kind == "pages" else 0
            problem = (TOO_LARGE_PROBLEMS.get(exc.kind, "too_long"), pages)
        except Exception as exc:
            # The file name and the parser's message can quote the manuscript, so neither is
            # logged.
            LOGGER.error(
                "File extraction failed (%s, %s)",
                Path(name).suffix.lower() or "no suffix",
                type(exc).__name__,
            )
            raw_text = check_text = ""
            problem = ("unreadable", 0)
        raw_text = raw_text.strip()
        words = len(raw_text.split())
        if problem:
            pass
        elif not raw_text:
            problem = ("scanned" if Path(name).suffix.lower() == ".pdf" else "empty", 0)
        elif words < MIN_DOCUMENT_WORDS:
            problem = ("short", words)
        elif len(raw_text) > MAX_DOCUMENT_CHARS:
            problem = ("too_long", words)

        if problem:
            if status is not None:
                status.update(
                    label="This file could not be checked", state="error", expanded=False
                )
        else:
            st.write("Checking citations, references and sentences...")
            st.session_state.failed_upload = None
            st.session_state.file_name = label or name
            st.session_state.file_type = Path(name).suffix.lower().lstrip(".")
            st.session_state.raw_text = raw_text
            st.session_state.check_text = check_text
            st.session_state.extraction_quality = document.quality.to_dict()
            st.session_state.source_kind = document.source_kind
            st.session_state.math_issues = check_math_definitions(check_text)
            st.session_state.bib_name = None
            st.session_state.bib_text = ""
            st.session_state.reference_results = []
            st.session_state.is_latex = Path(name).suffix.lower() == ".tex"
            st.session_state.rewrite_items = []
            st.session_state.rewrite_accepted = []
            st.session_state.rewrite_section = ""
            st.session_state.rewrite_note = ""
            st.session_state.last_step = STEPS[0]
            st.session_state.pop("step_choice", None)
            st.session_state.open_tool = None
            # Feedback belongs to the report it was given on.
            st.session_state.finding_feedback = {}
            # Kept so that start_sign_in can carry the document across the sign-in redirect.
            st.session_state.source_document = None if current_email() else (name, data, label)
            refresh_findings()
            counts = count_by_severity(st.session_state.findings)
            analytics.track(
                "report_ok",
                current_email(),
                file_type=file_type,
                findings=len(st.session_state.findings),
                high=counts["high"],
                medium=counts["medium"],
                low=counts["low"],
                words=words,
            )
            if status is not None:
                status.update(label="Report ready", state="complete", expanded=False)

    if problem:
        holder.empty()  # the message below says more than a collapsed error status would
        return fail(*problem)
    return True


def reset_document() -> None:
    """Return to the landing page and drop everything derived from the document."""
    state = st.session_state
    for key, value in {
        "file_name": None,
        "file_type": "",
        "source_document": None,
        "failed_upload": None,
        "raw_text": "",
        "check_text": "",
        "extraction_quality": None,
        "source_kind": "",
        "math_issues": [],
        "findings": [],
        "citation_summary": [],
        "finding_feedback": {},
        "bib_name": None,
        "bib_text": "",
        "reference_results": [],
        "journal_requirements": None,
        "is_latex": False,
        "rewrite_items": [],
        "rewrite_accepted": [],
        "rewrite_section": "",
        "rewrite_note": "",
        "rewrite_run": 0,
        "last_step": STEPS[0],
        "open_tool": None,
    }.items():
        state[key] = value
    # Per-report records and the widgets that hold values taken from the document.
    for key in list(state.keys()):
        if key in ("step_choice", "feedback_recorded") or key.startswith(("jr_", "decision_")):
            del state[key]


def is_sample() -> bool:
    """Whether the document on screen is the bundled sample paper."""
    return st.session_state.file_name == SAMPLE_NAME


def go_to(step: str) -> None:
    """Move to another step of the flow (button callback)."""
    st.session_state.step_choice = step


def set_decision(index: int, key: str) -> None:
    """Record the author's choice for one paragraph (radio callback)."""
    st.session_state.rewrite_accepted[index] = st.session_state[key] == USE_REWRITE


def set_all_decisions(use_rewrite: bool) -> None:
    """Use or decline every changed paragraph (button callback)."""
    st.session_state.rewrite_accepted = [
        use_rewrite and item.changed for item in st.session_state.rewrite_items
    ]
    # New widget keys, so the radios pick up the new values.
    st.session_state.rewrite_run += 1


def accepted_rewrite() -> str:
    """The section as the author has chosen it, or an empty string without a rewrite."""
    items = st.session_state.rewrite_items
    if not any(item.changed for item in items):
        return ""
    return final_text(items, st.session_state.rewrite_accepted)


def remove_bib() -> None:
    """Stop checking against the uploaded .bib file (button callback)."""
    st.session_state.bib_name = None
    st.session_state.bib_text = ""
    st.session_state.reference_results = []
    refresh_findings()


# ---------------------------------------------------------------------------
# Shared pieces
# ---------------------------------------------------------------------------


def apply_css() -> None:
    """Load local CSS when available."""
    css_path = ASSETS_DIR / "style.css"
    if css_path.exists():
        st.markdown(
            f"<style>{css_path.read_text(encoding='utf-8')}</style>",
            unsafe_allow_html=True,
        )


@st.cache_data(show_spinner=False)
def brand_mark() -> str:
    """The mark as an inline image; Streamlit's HTML sanitiser removes inline SVG."""
    path = ASSETS_DIR / "favicon.png"
    if not path.exists():
        return ""
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f'<img class="brand-mark" src="data:image/png;base64,{data}" alt="">'


def brand_html() -> str:
    """The mark and name, as HTML."""
    return f'<div class="brand">{brand_mark()}<span>{escape(APP_NAME)}</span></div>'


def icon(name: str) -> str:
    """A Material Symbols icon as HTML, drawn with the icon font Streamlit already loads."""
    return f'<span class="ms" aria-hidden="true">{escape(name)}</span>'


def section_head(eyebrow: str, title: str, text: str = "", anchor: str = "") -> None:
    """A section's small label, its heading and, optionally, one line of introduction."""
    anchor_attr = f' id="{escape(anchor)}"' if anchor else ""
    lead = f"<p>{escape(text)}</p>" if text else ""
    st.html(
        f'<div class="sec-head"{anchor_attr}><div class="eyebrow">{escape(eyebrow)}</div>'
        f'<h2 class="section-title">{escape(title)}</h2>{lead}</div>'
    )


def render_top_bar(new_document: bool = False) -> None:
    """Brand on the left; the account control and, if asked, a new-document button."""
    with st.container(key="topbar"):
        widths = [0.56, 0.22, 0.22] if new_document else [0.78, 0.22]
        columns = st.columns(widths, vertical_alignment="center")
        with columns[0]:
            st.html(brand_html())
        if new_document:
            with columns[1]:
                st.button("New document", on_click=reset_document, use_container_width=True)
        with columns[-1]:
            render_account()


def render_severity_counts(counts: dict[str, int], key: str) -> None:
    """Three counts, one per severity, kept in one row on every screen size."""
    with st.container(key=key):
        for column, severity in zip(st.columns(3), SEVERITIES, strict=True):
            with column:
                st.html(
                    f'<div class="metric-card metric-{severity}">'
                    f'<div class="metric-label">{escape(SEVERITY_LABELS[severity])}</div>'
                    f'<div class="metric-value">{counts[severity]}</div></div>'
                )


def text_panel(label: str, body_html: str) -> None:
    """Render a labelled block of already-escaped manuscript text."""
    st.html(
        f'<div class="panel-label">{escape(label)}</div>'
        f'<div class="text-panel">{body_html}</div>'
    )


def render_footer() -> None:
    """Render the footer with links to the legal pages and, when set, the contact address."""
    # The legal pages open in a new tab, so the manuscript in this session is kept.
    links = [
        f'<a href="?page={page}" target="_blank">{escape(title)}</a>'
        for page, (title, _) in LEGAL_PAGES.items()
    ]
    if CONTACT_EMAIL:
        address = escape(CONTACT_EMAIL)
        links.append(f'<a href="mailto:{address}">{address}</a>')
    with st.container(key="sec_footer"):
        st.html(
            f'<footer><div class="footer-about">{brand_html()}'
            f'<div class="footer-line">&copy; {datetime.now().year} {escape(APP_NAME)} &middot; '
            "Automated checks support your own review; they do not replace it.</div></div>"
            f'<div class="footer-links">{"".join(links)}</div></footer>'
        )


# ---------------------------------------------------------------------------
# Legal pages
# ---------------------------------------------------------------------------


def legal_page_text(page: str) -> str:
    """Markdown of a legal page, without its editor notes and with the contact line filled in."""
    text = (LEGAL_DIR / LEGAL_PAGES[page][1]).read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    contact = f"You can contact us at {CONTACT_EMAIL}." if CONTACT_EMAIL else ""
    return text.replace(CONTACT_MARKER, contact).strip()


def render_legal_page(page: str) -> None:
    """Render the privacy notice or the terms of use."""
    with st.container(key="sec_pagehead"):
        st.html(
            '<div class="legal-head">'
            f'<a class="nav-home" href="./" target="_self">{brand_html()}</a>'
            '<a class="back-link" href="./">&larr; Back to ScholarFix</a></div>'
        )
    with st.container(key="sec_legal"):
        st.markdown(legal_page_text(page))


# ---------------------------------------------------------------------------
# Accounts and billing
# ---------------------------------------------------------------------------


@st.cache_resource
def account_store() -> AccountStore:
    """The ledger and account records, shared by all sessions.

    Raises ``DatabaseUnavailable`` if the database cannot be reached. A failure is not
    cached, so a later run tries again; callers catch it and keep the free checks working.
    """
    store = open_store(DATABASE_URL, DB_PATH, connect_timeout=DATABASE_CONNECT_TIMEOUT)
    analytics.configure(store, ANALYTICS_SALT)
    return store


@st.cache_resource
def billing_gateway() -> StripeGateway | None:
    """The Stripe gateway, or ``None`` when payments are not configured or not allowed.

    A live key outside production, or a test key in production, is refused.
    """
    if not STRIPE_SECRET_KEY:
        return None
    try:
        return StripeGateway(STRIPE_SECRET_KEY, app_env=APP_ENV)
    except BillingError as exc:
        # The message names the setting only; it never contains the key.
        LOGGER.error("Payments are off: %s", exc)
        return None


@st.cache_data(ttl=600, show_spinner=False)
def plan_price(price_id: str) -> str:
    """Price of a plan as Stripe holds it, or an empty string if it cannot be read."""
    gateway = billing_gateway()
    try:
        return gateway.price_label(price_id) if gateway else ""
    except BillingError:
        return ""


def current_email() -> str | None:
    """Email of the signed-in account, or ``None`` for a visitor.

    The email comes only from the identity token (``st.user``); an address the provider
    marks as unverified is refused.
    """
    if DEV_MODE:
        return DEV_EMAIL
    return identity_email()


def sign_in_unavailable() -> None:
    """Tell the visitor that sign-in cannot start.

    A toast, because the header's Sign in button sits in a narrow column: a message placed
    there would push the logo and the menu out of line.
    """
    st.toast(SIGN_IN_UNAVAILABLE, icon=":material/error:", duration="long")


def start_sign_in() -> None:
    """Send the visitor to the sign-in provider, keeping the open manuscript for their return.

    The document is held in memory for 15 minutes under a random token that a first-party
    cookie carries across the redirect; ``main`` restores it when the visitor comes back.
    """
    if not auth_configured():
        LOGGER.warning("Sign-in is not configured: the Streamlit secrets have no [auth] block")
        sign_in_unavailable()
        return
    token = None
    source = st.session_state.get("source_document")
    if not source and st.session_state.get("file_name") == SAMPLE_NAME and SAMPLE_PATH.exists():
        source = (SAMPLE_PATH.name, SAMPLE_PATH.read_bytes(), SAMPLE_NAME)
    if source and st.session_state.get("raw_text"):
        token = handover.stash(*source)
        if token:
            st.html(handover.set_cookie_script(token), unsafe_allow_javascript=True)
            # Give the browser time to run the script before the sign-in redirect arrives.
            time.sleep(handover.COOKIE_SETTLE_SECONDS)
    try:
        st.login()
    except Exception:
        handover.claim(token)  # nobody will come back for it
        LOGGER.exception("Sign-in is not configured")
        sign_in_unavailable()


def sync_account() -> None:
    """Record the sign-in, grant the free trial once, and settle a payment being returned from.

    Runs on every page. If the database is down the page carries on without accounts.
    """
    email = current_email()
    outcome = st.query_params.get("checkout")
    try:
        store = account_store()
        retry_pending_releases(store)
        if email and st.session_state.get("synced_email") != email:
            new_account = store.touch_account(email)
            store.ensure_trial(email, FREE_TRIAL_WORDS, analytics.user_hash(email))
            st.session_state.synced_email = email
            analytics.track("sign_in", email, new_account=new_account)
    except DatabaseUnavailable:
        LOGGER.warning("Account database unavailable; continuing without accounts")
        if outcome == "success":
            st.warning(
                "If your payment went through, we cannot add the words just now. They will be "
                "added automatically once it is confirmed; please check again in a few minutes."
            )
            st.query_params.clear()
        return

    if not outcome:
        return
    gateway = billing_gateway()
    plans = load_plans(BILLING_PLANS_PATH, STRIPE_PRICE_IDS)
    returned_id = st.query_params.get("session_id")
    # The id is only a hint. settle_checkouts reads it from Stripe only if it is one of this
    # account's pending checkouts, and credits the session's own buyer (SEC-15).
    returned_id = returned_id if valid_session_id(returned_id) else ""
    try:
        if outcome == "success":
            added = (
                settle_checkouts(
                    store, gateway, plans, email=email, session_id=returned_id or None,
                    source="return",
                )
                if gateway
                else 0
            )
            st.success(
                f"Payment received: {added:,} words added to your account. If you have a "
                "manuscript open in another tab, go back to it and press Refresh my balance."
                if added
                else "Thank you. We are confirming your payment, which can take a minute. If the "
                "words are not in your balance yet, press Refresh my balance in the account menu."
            )
        elif outcome == "cancelled":
            if gateway and email:
                # Credit anything paid in another tab before the cancelled one.
                settle_checkouts(store, gateway, plans, email=email, source="return")
            st.info(
                "The payment was cancelled. You have not been charged. The unfinished payment "
                "page closes by itself; you can start a new purchase from the account menu."
            )
    except DatabaseUnavailable:
        LOGGER.warning("Account database unavailable while settling a checkout")
        st.warning(
            "We cannot update your balance just now. Any payment you made will be added "
            "automatically; please check again in a few minutes."
        )
    st.session_state.pop("checkout_url", None)
    st.query_params.clear()


def refresh_balance() -> None:
    """Credit any payments completed in another tab (button callback)."""
    email = current_email()
    gateway = billing_gateway()
    if email and gateway:
        try:
            settle_checkouts(
                account_store(), gateway, load_plans(BILLING_PLANS_PATH, STRIPE_PRICE_IDS),
                email=email, source="refresh",
            )
        except DatabaseUnavailable:
            st.toast("Your balance cannot be refreshed just now. Please try again in a minute.")


def add_test_words() -> None:
    """Credit words without payment. Offered in development mode only."""
    if DEV_MODE:
        try:
            account_store().add_words(DEV_EMAIL, 5000, "Test words (development)")
        except DatabaseUnavailable:
            st.toast("The account database is not available.")


def render_buy_options(email: str) -> None:
    """Offer the word packs that have a Stripe price."""
    gateway = billing_gateway()
    plans = [
        plan
        for plan in load_plans(BILLING_PLANS_PATH, STRIPE_PRICE_IDS).values()
        if plan.configured
    ]
    if not gateway or not plans:
        st.caption("Buying more words is not available yet.")
        return

    st.markdown("**Buy more words**")
    for plan in plans:
        price = plan_price(plan.stripe_price_id)
        label = f"{plan.label} for {price}" if price else plan.label
        if st.button(label, key=f"buy_{plan.id}", use_container_width=True):
            try:
                st.session_state.checkout_url = start_checkout(
                    account_store(), gateway, plan, email, APP_BASE_URL
                )
            except (BillingError, DatabaseUnavailable):
                LOGGER.exception("Could not start checkout")
                st.error("We could not start the payment. Please try again in a moment.")
    if st.session_state.get("checkout_url"):
        st.link_button(
            "Continue to secure payment",
            st.session_state.checkout_url,
            type="primary",
            use_container_width=True,
        )
        st.caption(
            "Payment opens in a new tab and is handled by Stripe; this app never sees your "
            "card. Afterwards, come back here and press Refresh my balance."
        )
    st.button("Refresh my balance", on_click=refresh_balance, use_container_width=True)


def render_account() -> None:
    """Render the account control; if the account service fails, say so and carry on."""
    try:
        render_account_menu()
    except DatabaseUnavailable:
        st.caption(SERVICE_MESSAGES["accounts"])
    except Exception as exc:  # noqa: BLE001 - the page must still load
        LOGGER.error("Account menu failed (%s)", type(exc).__name__)
        st.caption(SERVICE_MESSAGES["accounts"])


def render_account_menu() -> None:
    """Render the sign-in button, or the account menu with the word balance."""
    email = current_email()
    if not email:
        if not DEV_MODE and signed_in():
            # Signed in, but the identity token holds no verified email address.
            with st.popover("Account", use_container_width=True):
                st.caption(
                    "Your sign-in did not give us a verified email address, so we cannot open "
                    "an account. Sign out and sign in with another account."
                )
                st.button("Sign out", on_click=st.logout, use_container_width=True)
            return
        if st.button("Sign in", use_container_width=True):
            start_sign_in()
        return

    try:
        store = account_store()
        balance = store.balance(email)
        history = store.history(email, limit=8)
    except DatabaseUnavailable:
        with st.popover("Account", use_container_width=True):
            st.caption(f"Signed in as {md_text(email)}")
            st.warning(
                "Your account cannot be reached just now. The checks and the report still "
                "work; please try again in a minute."
            )
            if not DEV_MODE:
                st.button("Sign out", on_click=st.logout, use_container_width=True)
        return

    with st.popover(f"{balance:,} words left", use_container_width=True):
        st.caption(f"Signed in as {md_text(email)}")
        st.write(
            "Checks and reports are free. A rewrite uses one word of your allowance for "
            "each word rewritten."
        )
        render_buy_options(email)
        if DEV_MODE:
            st.button("Add 5,000 test words", on_click=add_test_words, use_container_width=True)

        if history:
            st.markdown("**Recent activity**")
            for entry in history:
                st.text(f"{entry.created_at[:10]}  {entry.delta:+,}  {entry.reason}")
        if not DEV_MODE:
            st.button("Sign out", on_click=st.logout, use_container_width=True)

        if st.toggle("Delete my account", key="delete_account_open"):
            st.caption(
                "This deletes your word balance and history, any unfinished payments, and the "
                "usage and feedback records linked to you. Records of completed purchases are "
                "kept for accounting, with your email replaced by an anonymous code, and so is "
                "a record that this email has had the free trial, so it is not given again. "
                "Unused words are lost. This cannot be undone."
            )
            confirm = st.text_input("Type DELETE to confirm", key="delete_account_confirm")
            if st.button(
                "Delete my account permanently",
                type="primary",
                disabled=confirm.strip().upper() != "DELETE",
                use_container_width=True,
            ):
                try:
                    store.delete_account(email, analytics.user_hash(email))
                except DatabaseUnavailable:
                    st.error("We could not delete your account just now. Please try again.")
                else:
                    # Counted without the user, so nothing links the deletion back to them.
                    analytics.track("account_deleted")
                    st.session_state.pop("synced_email", None)
                    st.session_state.pop("checkout_url", None)
                    if DEV_MODE:
                        st.success("The development account has been deleted.")
                    else:
                        st.logout()


# ---------------------------------------------------------------------------
# Landing page and information pages
# ---------------------------------------------------------------------------

# Query-parameter value -> tab label, in the order the tabs appear.
INFO_PAGES = {
    "how": "How it works",
    "pricing": "Pricing",
    "faq": "Questions",
    "about": "About",
}
# Query-parameter value -> (page heading, one line under it).
PAGE_HEADS = {
    "how": ("How it works", "Three steps, then what each check looks for."),
    "pricing": (
        "Pricing",
        "The checks are free. You pay only for rewrites, by the word.",
    ),
    "faq": ("Questions", "Short answers about files, privacy and rewrites."),
    "about": ("About ScholarFix", "What it is for and how it handles your manuscript."),
}
# Examples on the landing page: key -> (title, description, step to open).
TRY_CARDS = {
    "citations": (
        "Check the references",
        "Citations with no reference, references you never cite, numbering gaps and "
        "duplicates.",
        "Report",
    ),
    "sentences": (
        "Find sentences to fix",
        "Overlong sentences, repeated words and undefined acronyms, quoted with their section.",
        "Report",
    ),
    "rewrite": (
        "See a suggested rewrite",
        "Every change is marked, and you accept or reject it paragraph by paragraph.",
        "Improve",
    ),
}
_REPEATED_WORD_RE = re.compile(r"\b(\w+) \1\b", re.IGNORECASE)


def render_nav(active: str | None = None) -> None:
    """Brand, the information tabs and the account control, for pages with no document."""
    links = "".join(
        f'<a href="?page={page}" target="_self"'
        f'{" class=active aria-current=page" if page == active else ""}>{escape(label)}</a>'
        for page, label in INFO_PAGES.items()
    )
    with st.container(key="topbar"):
        brand, account = st.columns([0.84, 0.16], vertical_alignment="center")
        with brand:
            st.html(
                '<div class="nav">'
                f'<a class="nav-home" href="./" target="_self">{brand_html()}</a>'
                f'<nav class="nav-links" aria-label="Main">{links}</nav></div>'
            )
        with account:
            render_account()


@st.cache_data(show_spinner=False)
def sample_report() -> list | None:
    """Findings for the bundled sample paper, or ``None`` if it cannot be checked."""
    try:
        document = extract_document_with_quality(SAMPLE_PATH.name, SAMPLE_PATH.read_bytes())
    except Exception:
        LOGGER.exception("Could not check the sample paper")
        return None
    report = analyse_citations(document.check_text, "")
    return build_findings(
        document.raw_text.strip(),
        report,
        check_math_definitions(document.check_text),
        quality=document.quality,
        check_text=document.check_text,
        source_kind=document.source_kind,
    )


def try_preview(key: str, findings: list) -> str:
    """A short, escaped extract from the sample report for one example card."""
    if key == "rewrite":
        return diff_highlight(EXAMPLE_ORIGINAL, EXAMPLE_REWRITE)
    if key == "citations":
        finding = next((f for f in findings if f.category == "Citations"), None)
        if finding is None:
            return ""
        return (
            f'<span class="pill pill-{finding.severity}">'
            f"{escape(SEVERITY_LABELS[finding.severity])}</span>"
            f"<b>{escape(finding.title)}</b><br>{escape(finding.detail)}"
        )
    quoted = [f for f in findings if f.category == "Clarity" and f.quotes]
    if not quoted:
        return ""

    def repeat_position(finding) -> int:
        match = _REPEATED_WORD_RE.search(finding.quotes[0].text)
        return match.start() if match else len(finding.quotes[0].text) + 1_000

    # A repeated word near the start of its quote makes the clearest short example.
    finding = min(quoted, key=repeat_position)
    quote = _REPEATED_WORD_RE.sub(r"<mark>\g<0></mark>", escape(finding.quotes[0].text))
    return f"<b>{escape(finding.title)}</b><br>{quote}"


def open_example(step: str) -> None:
    """Load the sample paper and go to a step (button callback)."""
    if load_document(SAMPLE_PATH.name, SAMPLE_PATH.read_bytes(), SAMPLE_NAME):
        st.session_state.step_choice = step


def render_try_cards() -> None:
    """Three cards that each open the sample paper at the part they describe."""
    findings = sample_report() or []
    section_head(
        "Example",
        "Try it on our sample paper",
        "A short synthetic LaTeX article on estuary mixing, written with deliberate mistakes; "
        "the study and its references are invented. Open any card to see the full report.",
        anchor="try",
    )
    columns = st.columns(len(TRY_CARDS), gap="medium")
    for column, (key, (title, text, step)) in zip(columns, TRY_CARDS.items(), strict=True):
        with column, st.container(key=f"try_{key}"):
            st.html(
                f'<div class="try-head"><span>{escape(title)}</span>'
                f'<span class="try-arrow">{icon("arrow_outward")}</span></div>'
                f'<div class="try-text">{escape(text)}</div>'
                f'<div class="try-preview">{try_preview(key, findings)}</div>'
            )
            st.button(
                f"Open the example: {title}",
                key=f"open_{key}",
                on_click=open_example,
                args=(step,),
                disabled=not SAMPLE_PATH.exists(),
            )


def render_steps() -> None:
    """The three steps of the flow as numbered cards."""
    steps = [
        ("Upload", "Add a PDF, Word or LaTeX file. The checks start straight away."),
        ("Read the report", "Work through the findings, most serious first."),
        ("Improve and download", "Ask for a rewrite if you want one, then download the report."),
    ]
    cards = "".join(
        f'<div class="card"><div class="step-number">{index}</div>'
        f'<div class="card-title">{escape(title)}</div>'
        f'<div class="card-text">{escape(text)}</div></div>'
        for index, (title, text) in enumerate(steps, start=1)
    )
    st.html(f'<div class="card-grid">{cards}</div>')


def pack_lines(plans, price_of) -> list[str]:
    """One line per word pack that has a Stripe price, with its price when known."""
    lines = []
    for plan in plans:
        if not plan.configured:
            continue
        price = price_of(plan.stripe_price_id)
        lines.append(
            f"{plan.words:,} words for {price}"
            if price
            else f"{plan.words:,} words (price shown at checkout)"
        )
    return lines


def render_pricing() -> None:
    """Say what is free and what a rewrite costs."""
    cards = [
        (
            "Free, with no account",
            [
                "The checks, the report, reference verification, journal checks and export "
                "are free and need no account."
            ],
        ),
        (
            "Rewrites",
            [
                "A rewrite needs an account. Each word rewritten uses one word of your "
                f"allowance. New accounts get {FREE_TRIAL_WORDS:,} words free. More words come "
                "as one-off word packs; there is no subscription. Payment is handled by Stripe, "
                "and ScholarFix does not see your card details."
            ],
        ),
    ]
    # List packs only when they can be bought, as the account menu does.
    packs = (
        pack_lines(load_plans(BILLING_PLANS_PATH, STRIPE_PRICE_IDS).values(), plan_price)
        if billing_gateway()
        else []
    )
    if packs:
        cards.append(("Word packs", packs))
    else:
        cards.append(("Word packs", ["Word packs are not on sale yet."]))

    icons = ("task_alt", "edit_note", "inventory_2")
    html_cards = "".join(
        f'<div class="card"><div class="card-icon">{icon(name)}</div>'
        f'<div class="card-title">{escape(title)}</div>'
        f'<div class="card-text">{"<br>".join(escape(line) for line in lines)}</div></div>'
        for name, (title, lines) in zip(icons, cards, strict=True)
    )
    st.html(f'<div class="card-grid">{html_cards}</div>')


PRIVACY_HTML = (
    '<div class="privacy"><span class="privacy-icon"><span class="ms" aria-hidden="true">lock'
    "</span></span><div><b>Your manuscript stays yours.</b>"
    "<p>The checks run inside this app. Your file is held in memory for your session and is "
    "not saved; closing the tab discards it.</p>"
    "<p>Text leaves the app only when you ask. A rewrite sends the part you choose to "
    "OpenAI. Verifying references sends your reference list, and nothing else, to Crossref.</p>"
    "</div></div>"
)


def render_landing() -> None:
    """Explain the product in one screen and take the first upload."""
    if not st.session_state.get("landing_tracked"):
        st.session_state.landing_tracked = True
        analytics.track("landing_view")
    with st.container(key="sec_hero"):
        render_nav()
        with st.container(key="hero_grid"):
            pitch, upload = st.columns([1.15, 1], gap="large", vertical_alignment="center")
            with pitch:
                st.html(
                    '<div class="hero">'
                    '<span class="hero-tag">For papers and thesis chapters</span>'
                    '<h1 class="hero-title"><span class="hero-accent">Find the problems</span> '
                    "in your manuscript before a reviewer does</h1>"
                    '<p class="hero-text">Upload a draft paper or thesis chapter. ScholarFix '
                    "checks your citations against your reference list, points out the "
                    "sentences that are hard to read and, if you ask, suggests clearer "
                    "wording.</p>"
                    '<div class="hero-actions">'
                    f'<a class="ghost" href="#try">See it on a sample paper {icon("south")}</a>'
                    '<a class="ghost" href="?page=how" target="_self">How it works</a></div>'
                    '<div class="trust">'
                    f'<span>{icon("description")}PDF, Word or LaTeX</span>'
                    f'<span>{icon("format_quote")}Findings quoted from your text</span>'
                    f'<span>{icon("difference")}Rewrites with every change marked</span>'
                    "</div></div>"
                )
            with upload, st.container(key="upload_card"):
                st.html('<div class="upload-title">Check your manuscript</div>')
                uploaded_file = st.file_uploader(
                    "Upload your manuscript",
                    type=["pdf", "docx", "tex"],
                    help="PDF, Word (.docx) or LaTeX (.tex), up to 25 MB.",
                    label_visibility="collapsed",
                )
                with st.container(key="upload_actions"):
                    sample, note = st.columns([0.46, 0.54], vertical_alignment="center")
                    with sample:
                        try_sample = st.button(
                            "Try the sample paper",
                            icon=":material/description:",
                            disabled=not SAMPLE_PATH.exists(),
                        )
                    with note:
                        st.html(
                            '<div class="upload-note">Free, with no account. '
                            "Your file is not saved.</div>"
                        )
                # Inside the card, so a problem with the file is reported next to the upload.
                if uploaded_file and load_document(
                    uploaded_file.name, uploaded_file.getvalue()
                ):
                    st.rerun()
                if try_sample and load_document(
                    SAMPLE_PATH.name, SAMPLE_PATH.read_bytes(), SAMPLE_NAME
                ):
                    st.rerun()

    with st.container(key="sec_try"):
        render_try_cards()
    with st.container(key="sec_how"):
        section_head(
            "How it works",
            "From draft to report in three steps",
            "The checks start as soon as the file is read, and they need no account.",
        )
        render_steps()
    with st.container(key="sec_privacy"):
        st.html(PRIVACY_HTML)


def render_how_page() -> None:
    """The steps, then what each check looks for and what the app does not do."""
    render_steps()
    checks = [
        (
            "Citations and references",
            "Citations with no matching reference, references you never cite, gaps in the "
            "numbering and duplicate entries. For LaTeX you can add your .bib file, and "
            "ScholarFix matches each \\cite key against it and suggests the closest key "
            "when one is mistyped.",
        ),
        (
            "Reference verification",
            "On request, each reference is looked up in Crossref. You see DOIs that do not "
            "exist, entries whose title, year or authors disagree with the published record, "
            "and references that could not be found.",
        ),
        (
            "Journal requirements",
            "Choose a typical profile or enter your journal's limits: words in the main text "
            "and the abstract, required sections and citation style.",
        ),
        (
            "Clarity and structure",
            "Sentences longer than 40 words, a word repeated twice in a row, acronyms used "
            "more than once without a definition, an abstract over 300 words, and mathematics "
            "with no defining words such as \u201cwhere\u201d or \u201clet\u201d. Findings "
            "about sentences quote your text and name the section it comes from.",
        ),
        (
            "Rewrites",
            "Choose a section, the reader and how much to change. The changes are marked; you "
            "accept or reject each paragraph and download a Word file with tracked changes.",
        ),
    ]
    section_head("The checks", "What the checks look for")
    icons = ("link", "fact_check", "rule", "short_text", "edit_note")
    cards = "".join(
        f'<div class="card"><div class="card-icon">{icon(name)}</div>'
        f'<div class="card-title">{escape(title)}</div>'
        f'<div class="card-text">{escape(text)}</div></div>'
        for name, (title, text) in zip(icons, checks, strict=True)
    )
    st.html(f'<div class="card-grid wide-cards">{cards}</div>')
    section_head("Limits", "What it does not do")
    st.html(
        '<div class="notice">ScholarFix checks the writing and the references. It does '
        "not judge whether the science is correct, and it does not check for plagiarism. A "
        "scanned PDF contains only images, so it cannot be read; use the Word or LaTeX "
        "version instead. Text taken from a two-column PDF can come out in the wrong order, "
        "so a Word or LaTeX file gives more reliable findings.</div>"
    )


def render_pricing_page() -> None:
    """What is free and what a rewrite costs."""
    render_pricing()


FAQ = [
    (
        "Do I need an account?",
        "No, for the checks, the report and the downloads. You need one only to ask for a "
        "rewrite, because rewrites are counted against a word allowance.",
    ),
    (
        "Which files can I upload?",
        "PDF, Word (.docx) and LaTeX (.tex), up to 25 MB. LaTeX gives the most precise "
        "citation checks. A scanned PDF cannot be read, and text from a two-column PDF can "
        "come out in the wrong order.",
    ),
    (
        "Is my manuscript stored?",
        "No. The file is held in memory for your session and discarded when you close the "
        "tab or start a new document.",
    ),
    (
        "Who sees my text?",
        "The app runs on a hosting service, and the checks run there. Text goes to a further "
        "service only when you ask. A rewrite sends the section you choose to OpenAI. "
        "Verifying references sends only your reference list to Crossref. Both have their own "
        "terms; see the privacy notice linked below.",
    ),
    (
        "How are words counted for a rewrite?",
        "By the words in the paragraphs that are rewritten. Text with few spaces, such as a "
        "long formula, counts one word for every 10 characters. Very short passages such as "
        "headings, and any paragraph that fails, are not charged. The words for the chosen "
        "part are set aside when the rewrite starts, and those for paragraphs that were not "
        "rewritten are returned as soon as it finishes. Your balance is shown after each "
        "rewrite and in the account menu.",
    ),
    (
        "Can it tell me whether my paper will be accepted?",
        "No. It finds problems with citations, references and readability that reviewers often "
        "notice. It does not assess the research itself.",
    ),
]


def render_faq_page() -> None:
    """Common questions, answered briefly."""
    left, right = st.columns(2, gap="medium")
    for index, (question, answer) in enumerate(FAQ):
        with (left if index % 2 == 0 else right).expander(question):
            st.write(answer)


def render_about_page() -> None:
    """What ScholarFix is for and how it handles manuscripts."""
    st.html(
        '<div class="prose">'
        "<p>Reviewers and editors notice small faults quickly: a citation with no entry in the "
        "reference list, a reference cited nowhere, an abstract over the journal's limit, a "
        "sentence that runs to eighty words. Each is easy to fix once found, and easy to miss "
        "in a draft you have read many times.</p>"
        "<p>ScholarFix finds them before you submit. It reads the manuscript as you wrote it, "
        "in PDF, Word or LaTeX, and gives a report ordered by what matters most, with each "
        "finding quoted from your text. When a passage needs more than a correction, it can "
        "suggest clearer wording, with every change marked for you to accept or reject.</p>"
        "<p>The checks run inside the app and are free. Your file is not saved. Text goes "
        "to an outside service only when you ask for a rewrite or a reference lookup.</p>"
        "<p>ScholarFix supports your own review and a colleague's. It does not replace "
        "either.</p></div>"
    )
    if CONTACT_EMAIL:
        address = escape(CONTACT_EMAIL)
        st.html(
            f'<div class="prose">Questions and suggestions are welcome at '
            f'<a href="mailto:{address}">{address}</a>.</div>'
        )


INFO_RENDERERS = {
    "how": render_how_page,
    "pricing": render_pricing_page,
    "faq": render_faq_page,
    "about": render_about_page,
}


def render_info_page(page: str) -> None:
    """One of the information pages, under the same navigation as the landing page."""
    title, lead = PAGE_HEADS[page]
    with st.container(key="sec_pagehead"):
        render_nav(active=page)
        st.html(
            f'<div class="page-head"><h1 class="page-title">{escape(title)}</h1>'
            f'<p class="page-lead">{escape(lead)}</p></div>'
        )
    with st.container(key="sec_body"):
        INFO_RENDERERS[page]()
        st.html(
            '<div class="page-cta"><a href="./" target="_self">Check a manuscript &rarr;</a>'
            "</div>"
        )


# ---------------------------------------------------------------------------
# Workspace
# ---------------------------------------------------------------------------


def render_workspace_header() -> str:
    """Render the top bar, the document and the step bar; return the current step."""
    with st.container(key="sec_bar"):
        render_top_bar(new_document=True)
    metrics = readability_metrics(st.session_state.raw_text)
    step = st.session_state.get("step_choice") or st.session_state.last_step
    if step not in STEPS:
        step = STEPS[0]
    st.session_state.last_step = step
    with st.container(key="sec_dochead"):
        st.html(
            f'<h1 class="doc-name">{escape(st.session_state.file_name)}</h1>'
            f'<div class="doc-meta">{metrics["words"]:,} words &middot; '
            f'{metrics["sentences"]:,} sentences &middot; '
            f'{metrics["avg_sentence_len"]} words per sentence on average</div>'
        )
        if is_sample():
            st.html(
                '<div class="sample-note"><b>This is our synthetic sample paper.</b> It was '
                "written with deliberate mistakes so that you can see a full report; the study "
                "and its references are invented.</div>"
            )
        with st.container(key="stepbar"):
            for number, (column, name) in enumerate(
                zip(st.columns(len(STEPS), gap="small"), STEPS, strict=True), start=1
            ):
                with column:
                    st.button(
                        f"{number}. {STEP_LABELS[name]}",
                        key=f"step_{name}",
                        type="primary" if name == step else "secondary",
                        on_click=go_to,
                        args=(name,),
                        use_container_width=True,
                    )
    return step


def finding_key(finding) -> str:
    """A short, stable key for a finding: a hash of its severity, category and title."""
    text = "\x1f".join((finding.severity, finding.category, finding.title))
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def analytics_finding_key(finding) -> str:
    """A key for counting feedback by kind of finding, built from no manuscript text.

    The first 16 hex characters of a SHA-256 over the category, the severity and the title
    with every run of digits replaced by ``#``. Titles are fixed phrases with counts in them
    ("2 acronyms never spelled out"), so findings of one kind share a key.
    """
    template = re.sub(r"\d+", "#", finding.title)
    text = f"{finding.category}|{finding.severity}|{template}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def record_finding_feedback(finding, useful: bool) -> None:
    """Remember whether the author found a finding useful (button callback).

    The choice is held in the session, under ``finding_feedback``, and counted once in
    analytics by kind of finding. Only the key, category, severity and choice are sent, never
    the title, detail or quotes. Each finding's choice is counted once per session, even if
    pressed again; a changed choice is counted again.
    """
    useful = bool(useful)
    st.session_state.setdefault("finding_feedback", {})[finding_key(finding)] = useful
    # Per finding, not per kind: two findings of one kind each count once.
    recorded = st.session_state.setdefault("feedback_recorded", {})
    if recorded.get(finding_key(finding)) == useful:
        return
    recorded[finding_key(finding)] = useful
    analytics.record_finding_feedback(
        analytics_finding_key(finding), finding.category, finding.severity, useful,
        current_email(),
    )


def clear_finding_feedback(finding) -> None:
    """Take back a choice made with :func:`record_finding_feedback` (button callback)."""
    st.session_state.setdefault("finding_feedback", {}).pop(finding_key(finding), None)


def render_finding(finding) -> None:
    """Render one finding as a card. The severity is written out as well as coloured."""
    label = SEVERITY_LABELS[finding.severity]
    parts = [
        f'<div class="finding finding-{finding.severity}">',
        f'<div class="finding-head"><span class="pill pill-{finding.severity}">'
        f"{escape(label)}</span>"
        f'<span class="finding-category">{escape(finding.category)}</span></div>',
        f'<div class="finding-title">{escape(finding.title)}</div>',
    ]
    if finding.confidence != "high":
        # Written out, not shown by colour alone.
        parts.append(
            f'<div class="finding-confidence">{escape(CONFIDENCE_LABELS[finding.confidence])}'
            "</div>"
        )
    if finding.detail:
        parts.append(f'<div class="finding-detail">{escape(finding.detail)}</div>')
    for quote in finding.quotes:
        where = quote.location or "section not identified"
        parts.append(
            f'<div class="finding-quote">{escape(quote.text)}'
            f'<span class="finding-location">Where: {escape(where)}</span></div>'
        )
    if finding.suggestion:
        parts.append(
            f'<div class="finding-action"><b>What to do:</b> {escape(finding.suggestion)}</div>'
        )
    parts.append("</div>")
    st.html("".join(parts))


def render_finding_feedback(finding, widget_key: str) -> None:
    """A small control under a finding: was it useful, or not right?"""
    choice = st.session_state.get("finding_feedback", {}).get(finding_key(finding))
    with st.container(key=f"fb_{widget_key}"):
        if choice is None:
            prompt, useful_col, wrong_col, _ = st.columns(
                [0.3, 0.17, 0.2, 0.33], vertical_alignment="center"
            )
            with prompt:
                st.html('<div class="fb-prompt">Was this useful?</div>')
            with useful_col:
                st.button(
                    "Useful",
                    key=f"useful_{widget_key}",
                    type="tertiary",
                    icon=":material/thumb_up:",
                    help="Tell us this finding helped",
                    on_click=record_finding_feedback,
                    args=(finding, True),
                )
            with wrong_col:
                st.button(
                    "Not right",
                    key=f"wrong_{widget_key}",
                    type="tertiary",
                    icon=":material/thumb_down:",
                    help="Tell us this finding is wrong or not relevant",
                    on_click=record_finding_feedback,
                    args=(finding, False),
                )
            return
        text = "Thanks, noted as useful." if choice else "Thanks, noted as not right."
        note, undo, _ = st.columns([0.35, 0.17, 0.48], vertical_alignment="center")
        with note:
            st.html(f'<div class="fb-prompt">{text}</div>')
        with undo:
            st.button(
                "Change",
                key=f"undo_{widget_key}",
                type="tertiary",
                on_click=clear_finding_feedback,
                args=(finding,),
            )


def render_bib_control() -> None:
    """Let the author check citations against a .bib file."""
    if st.session_state.bib_name:
        st.write(f"Checking against **{md_text(st.session_state.bib_name)}**.")
        st.button("Remove this file", on_click=remove_bib)
        return

    bib_file = st.file_uploader(
        "Upload the .bib file used by this manuscript",
        type=["bib"],
        help="Every cited key is checked against the file.",
    )
    if bib_file:
        data = bib_file.getvalue()
        if len(data) > MAX_LATEX_BYTES:
            st.error(
                f"{md_text(bib_file.name)} is larger than {MAX_LATEX_BYTES // (1024 * 1024)} MB, "
                "far more than the references of one manuscript need. Export a .bib file with "
                "only the entries this manuscript cites, then upload that."
            )
            return
        st.session_state.bib_name = bib_file.name
        st.session_state.bib_text = decode_text(data)[0]
        st.session_state.reference_results = []
        refresh_findings()
        st.rerun()


def current_journal_requirements() -> JournalRequirements | None:
    """The journal requirements being checked, if any."""
    stored = st.session_state.journal_requirements
    return JournalRequirements.from_dict(stored) if stored else None


def apply_journal_profile() -> None:
    """Fill the requirement inputs from the chosen profile (selectbox callback)."""
    profile = load_profiles(JOURNAL_PROFILES_PATH).get(st.session_state.jr_profile)
    if profile:
        st.session_state.jr_abstract = profile.abstract_words
        st.session_state.jr_main = profile.main_text_words
        st.session_state.jr_refs = profile.max_references
        st.session_state.jr_sections = list(profile.required_sections)
        st.session_state.jr_style = profile.citation_style


def apply_journal_requirements() -> None:
    """Start checking against the entered requirements (button callback)."""
    st.session_state.journal_requirements = JournalRequirements.from_dict(
        {
            "name": st.session_state.jr_profile,
            "abstract_words": st.session_state.jr_abstract,
            "main_text_words": st.session_state.jr_main,
            "max_references": st.session_state.jr_refs,
            "required_sections": st.session_state.jr_sections,
            "citation_style": st.session_state.jr_style,
        }
    ).to_dict()
    refresh_findings()


def clear_journal_requirements() -> None:
    """Stop checking against journal requirements (button callback)."""
    st.session_state.journal_requirements = None
    refresh_findings()


def render_journal_control() -> None:
    """Let the author enter their journal's requirements."""
    profiles = load_profiles(JOURNAL_PROFILES_PATH)
    options = ["Custom", *profiles]
    stored = st.session_state.journal_requirements or {}
    # Widget values are dropped when this step is not on screen, so restore them.
    seed = {
        "jr_profile": stored.get("name") if stored.get("name") in options else "Custom",
        "jr_abstract": stored.get("abstract_words", 0),
        "jr_main": stored.get("main_text_words", 0),
        "jr_refs": stored.get("max_references", 0),
        "jr_sections": list(stored.get("required_sections", [])),
        "jr_style": stored.get("citation_style", "Either"),
    }
    for key, value in seed.items():
        st.session_state.setdefault(key, value)

    st.selectbox("Start from", options, key="jr_profile", on_change=apply_journal_profile)
    st.caption(
        "The profiles are starting points, not the rules of a particular journal. "
        "Enter the limits from your journal's author guidelines. Zero means no limit."
    )
    abstract_col, main_col, refs_col = st.columns(3)
    with abstract_col:
        st.number_input("Abstract word limit", min_value=0, step=10, key="jr_abstract")
    with main_col:
        st.number_input("Main text word limit", min_value=0, step=100, key="jr_main")
    with refs_col:
        st.number_input("Most references allowed", min_value=0, step=5, key="jr_refs")
    st.multiselect("Sections that must be present", list(SECTION_PATTERNS), key="jr_sections")
    st.radio("Citation style", CITATION_STYLES, key="jr_style", horizontal=True)

    apply_col, clear_col, _ = st.columns([0.3, 0.3, 0.4])
    with apply_col:
        st.button(
            "Check my manuscript",
            type="primary",
            on_click=apply_journal_requirements,
            use_container_width=True,
        )
    with clear_col:
        if stored:
            st.button(
                "Stop checking", on_click=clear_journal_requirements, use_container_width=True
            )


def reference_check_wait(now: float | None = None) -> int:
    """Minutes until this session may verify references again; 0 if it may now (SEC-5).

    Each session may start ``REFERENCE_CHECKS_PER_HOUR`` runs in any hour.
    """
    now = time.time() if now is None else now
    runs = [moment for moment in st.session_state.get("reference_runs", []) if now - moment < 3600]
    st.session_state.reference_runs = runs
    if not REFERENCE_CHECKS_PER_HOUR or len(runs) < REFERENCE_CHECKS_PER_HOUR:
        return 0
    oldest = sorted(runs)[-REFERENCE_CHECKS_PER_HOUR]
    return max(1, -(-int(3600 - (now - oldest)) // 60))


def render_reference_control() -> None:
    """Let the author verify the reference list against Crossref."""
    references = collect_references(st.session_state.check_text, st.session_state.bib_text)
    if not references:
        st.write(
            "We could not find a reference list to check. For a LaTeX manuscript that uses "
            "BibTeX, add the .bib file above first."
        )
        return

    count = min(len(references), MAX_REFERENCES)
    st.write(
        f"Looks up {count} {'reference' if count == 1 else 'references'} in Crossref, the "
        "registry publishers use for DOIs. It confirms that each one exists and that the "
        "title, year and first author agree with the published record."
    )
    notes = [
        "This sends your reference list to Crossref (crossref.org). "
        "Your manuscript text is not sent. Crossref asks for a steady pace, so a long list "
        "can take a minute or two."
    ]
    if len(references) > MAX_REFERENCES:
        notes.append(f"Only the first {MAX_REFERENCES} references are checked.")
    st.caption(" ".join(notes))

    label = "Verify again" if st.session_state.reference_results else "Verify references"
    if not st.button(label, type="primary"):
        return
    wait = reference_check_wait()
    if wait:
        st.warning(
            f"You have verified references {REFERENCE_CHECKS_PER_HOUR} times in the last hour, "
            "which is the limit we keep to so that Crossref's free service is not overloaded. "
            f"You can verify again in about {wait} {'minute' if wait == 1 else 'minutes'}. "
            "The rest of the report is unaffected."
        )
        return
    st.session_state.setdefault("reference_runs", []).append(time.time())

    progress = st.progress(0.0, text="Looking up references...")
    results = verify_references(
        references[:MAX_REFERENCES],
        on_progress=lambda done, total: progress.progress(
            done / total, text=f"Looked up {done} of {total} references"
        ),
    )
    progress.empty()
    if results and all(result.status == REFERENCE_ERROR for result in results):
        st.error(SERVICE_MESSAGES["crossref"])
        if DEV_MODE:
            st.caption(f"Developer detail: {md_text(results[0].detail)}")
        return
    st.session_state.reference_results = results
    refresh_findings()
    st.rerun()


def verdict(counts: dict[str, int]) -> tuple[str, str]:
    """A one-sentence summary of the report, and its tone: ``high``, ``medium`` or ``clear``."""
    high = counts["high"]
    other = counts["medium"] + counts["low"]
    if high:
        text = f"{high} {'thing' if high == 1 else 'things'} to fix before you submit"
        return "high", text + (f", and {other} more worth a look." if other else ".")
    if other:
        return "medium", (
            f"Nothing that must be fixed before you submit. {other} "
            f"{'point is' if other == 1 else 'points are'} worth a look."
        )
    return "clear", (
        "No issues found. The checks cover citations, references, abstract length, sentence "
        "length, repeated words, acronyms and undefined notation; a careful read is still "
        "worth your time."
    )


def toggle_tool(key: str) -> None:
    """Open one of the extra checks, or close it if it is open (button callback)."""
    st.session_state.open_tool = None if st.session_state.open_tool == key else key


def extra_checks() -> list[tuple[str, str, str, str, str]]:
    """The extra checks as (key, title, description, status, action)."""
    state = st.session_state
    checks = []
    if state.is_latex:
        checks.append(
            (
                "bib",
                "Your BibTeX file",
                "Check every cited key against the .bib file the manuscript uses.",
                f"Using {state.bib_name}" if state.bib_name else "Not added",
                "Add the .bib file" if not state.bib_name else "Change",
            )
        )
    results = state.reference_results
    confirmed = sum(result.status == REFERENCE_CONFIRMED for result in results)
    checks.append(
        (
            "refs",
            "References online",
            "Confirm that each reference exists and matches the published record.",
            f"{confirmed} of {len(results)} confirmed" if results else "Not run",
            "Verify references" if not results else "See details",
        )
    )
    requirements = current_journal_requirements()
    checks.append(
        (
            "journal",
            "Journal requirements",
            "Check word limits, the number of references and required sections.",
            f"Checking: {requirements.name or 'your limits'}" if requirements else "Not set",
            "Set the limits" if not requirements else "Change",
        )
    )
    return checks


def render_extra_checks() -> None:
    """Cards for the optional checks; the open one is shown in full below them."""
    renderers = {
        "bib": render_bib_control,
        "refs": render_reference_control,
        "journal": render_journal_control,
    }
    checks = extra_checks()
    if st.session_state.open_tool not in {check[0] for check in checks}:
        st.session_state.open_tool = None

    st.html('<h2 class="group-title">More checks</h2>')
    for column, (key, title, text, status, action) in zip(
        st.columns(len(checks), gap="small"), checks, strict=True
    ):
        is_open = st.session_state.open_tool == key
        with column, st.container(border=True, key=f"tool_{key}"):
            st.html(
                f'<div class="tool-title">{escape(title)}</div>'
                f'<div class="tool-text">{escape(text)}</div>'
                f'<div class="tool-status">{escape(status)}</div>'
            )
            st.button(
                "Close" if is_open else action,
                key=f"open_{key}",
                on_click=toggle_tool,
                args=(key,),
                use_container_width=True,
            )
    if st.session_state.open_tool:
        with st.container(border=True, key="tool_panel"):
            renderers[st.session_state.open_tool]()


def checks_overview(state, metrics: dict) -> list[tuple[str, str, bool]]:
    """What was checked, as ``(name, result, was_run)``, for the "What we checked" panel."""
    count = metrics["sentences"]
    sentences = f"{count:,} {'sentence' if count == 1 else 'sentences'}"
    if state.citation_summary:
        citations = " ".join(state.citation_summary)
    else:
        citations = (
            "No citations or reference list were found in the text, so there was nothing to "
            "match. If the manuscript has them, check the extracted text below."
        )
    rows = [
        ("Citations and references", citations, True),
        (
            "Writing",
            f"{sentences} read for length, repeated words and acronyms with no definition; the "
            "abstract was checked against a 300-word limit.",
            True,
        ),
        (
            "Notation",
            "Mathematical symbols were checked for defining words such as \u201cwhere\u201d.",
            True,
        ),
    ]
    if state.is_latex:
        rows.append(
            (
                "Your BibTeX file",
                f"Every cited key was checked against {state.bib_name}."
                if state.bib_name
                else "Add the .bib file under More checks to match each cited key.",
                bool(state.bib_name),
            )
        )
    results = state.reference_results
    if results:
        confirmed = sum(result.status == REFERENCE_CONFIRMED for result in results)
        found = f"{confirmed} of {len(results)} references confirmed against Crossref."
        rows.append(("References online", found, True))
    else:
        rows.append(
            (
                "References online",
                "Looks each reference up in Crossref. It runs only if you ask.",
                False,
            )
        )
    requirements = current_journal_requirements()
    rows.append(
        (
            "Journal requirements",
            f"Checked against {requirements.name or 'the limits you entered'}."
            if requirements
            else "Enter your journal's limits under More checks to compare them.",
            bool(requirements),
        )
    )
    return rows


def render_checks_overview(open_by_default: bool) -> None:
    """The "What we checked" panel: each check, whether it ran and what it covered."""
    metrics = readability_metrics(st.session_state.raw_text)
    with st.expander("What we checked", expanded=open_by_default):
        for name, result, was_run in checks_overview(st.session_state, metrics):
            status = "Done" if was_run else "Not run"
            st.markdown(f"**{name}** ({status}). {md_text(result)}")


def extraction_notice(stored_quality: dict | None) -> str:
    """What to say when the text was not read cleanly from the file; ``""`` when it was."""
    if not stored_quality or stored_quality.get("level") == "good":
        return ""
    quality = ExtractionQuality.from_dict(stored_quality)
    if quality.is_good:
        return ""
    advice = "Check the text below before acting on the findings."
    if quality.source == "pdf":
        advice = (
            "If you have the Word or LaTeX file, upload that instead: we read those more "
            "reliably than a PDF. Otherwise, check the text below before acting on the findings."
        )
    return " ".join([quality.summary(), *quality.reasons, advice])


def render_report_step() -> None:
    """Render the verdict, the optional checks and the prioritised findings."""
    findings = st.session_state.findings
    counts = count_by_severity(findings)

    tone, text = verdict(counts)
    st.html(f'<div class="verdict verdict-{tone}">{escape(text)}</div>')
    if st.session_state.file_type == "pdf":
        st.caption(
            "This file is a PDF. Text taken from a PDF, especially one with two columns, can "
            "come out in the wrong order, which makes findings about sentences less reliable. "
            "Open \u201cSee the text we read\u201d at the bottom to check, or upload the Word or "
            "LaTeX version."
        )
    render_severity_counts(counts, key="counts_report")
    render_extra_checks()

    if not findings:
        st.html(
            '<div class="all-clear"><b>No findings.</b> Every check that ran found nothing to '
            "report. \u201cWhat we checked\u201d below lists what was covered, and what was not "
            "run.</div>"
        )

    seen: dict[str, int] = {}
    for severity in SEVERITIES:
        group = [finding for finding in findings if finding.severity == severity]
        if not group:
            continue
        st.html(f'<h2 class="group-title">{escape(SEVERITY_LABELS[severity])}</h2>')
        for finding in group:
            key = finding_key(finding)
            seen[key] = seen.get(key, 0) + 1
            render_finding(finding)
            render_finding_feedback(finding, f"{key}_{seen[key]}")

    st.html('<h2 class="group-title">Details</h2>')
    render_checks_overview(open_by_default=not findings)
    notice = extraction_notice(st.session_state.get("extraction_quality"))
    if notice:
        st.warning(notice)
    with st.expander("See the text we read from your document"):
        st.caption(
            "The start of the text the checks read (the first 6,000 characters). If it does "
            "not look like your manuscript, the file did not convert cleanly and the findings "
            "above may be unreliable."
        )
        st.text_area(
            "Extracted text",
            st.session_state.raw_text[:6000],
            height=280,
            disabled=True,
            label_visibility="collapsed",
        )

    st.button("Next: improve the writing", type="primary", on_click=go_to, args=(STEPS[1],))


def rewrite_choices() -> dict[str, str]:
    """Parts of the manuscript that can be rewritten, as label -> text."""
    if st.session_state.is_latex:
        source = st.session_state.check_text
        sections = latex_sections(source)
        whole = latex_body(source)
    else:
        sections = list_sections(st.session_state.raw_text)
        whole, _references = split_reference_list(st.session_state.raw_text)

    choices: dict[str, str] = {}
    for name, body in sections:
        choices.setdefault(f"{name} ({len(body.split()):,} words)", body)
    choices[WHOLE_DOCUMENT] = whole
    return choices


def return_reserved_words(
    store: AccountStore, email: str, reservation: Reservation, used: int
) -> int | None:
    """Give back the words of a reservation that were not used; returns the new balance.

    Returns ``None`` if the database cannot be reached. The release is then kept in the
    session and tried again on the next run by ``retry_pending_releases``; its reference
    (``release:<id>``) makes a repeat add nothing.
    """
    unused = reservation.words - used
    if not unused:
        return reservation.balance
    reason = f"Rewrite: {unused:,} unused words returned"
    try:
        return store.release(email, reservation.id, unused, reason)
    except DatabaseUnavailable:
        # The reservation id is random and names nobody; it finds the ledger row.
        LOGGER.error("Reserved words not yet returned (reservation %s)", reservation.id)
        st.session_state.setdefault("pending_releases", []).append(
            (email, reservation.id, unused, reason)
        )
        return None


def retry_pending_releases(store: AccountStore) -> None:
    """Return reserved words that a database outage kept back during an earlier run."""
    pending = st.session_state.get("pending_releases") or []
    while pending:
        store.release(*pending[0])  # raises DatabaseUnavailable while the outage lasts
        pending.pop(0)


def run_rewrite(label: str, text: str, tone: str, audience: str, amount: str) -> None:
    """Rewrite the chosen part, charge for the checked rewrites only, and store the result.

    The words the part could use are reserved before anything is sent, under the account's
    lock, so two tabs cannot both spend one balance. Once the rewrites have been checked, the
    words of every passage that was not rewritten go back to the account, once. If the process
    stops between the two steps, the customer loses at most the words reserved for this one
    request, which ``REWRITE_MAX_WORDS_PER_REQUEST`` caps. The ledger then holds a
    ``reserve:<id>`` charge with no ``release:<id>`` credit, so the loss can be found and put
    right by hand.
    """
    latex = st.session_state.is_latex
    section = label.split(" (")[0]
    passages = plan_latex_passages(text) if latex else plan_passages(text)
    passages, was_cut = limit_passages(passages, REWRITE_MAX_CHARS, REWRITE_MAX_WORDS_PER_REQUEST)
    temperature, instruction = REWRITE_AMOUNTS[amount]

    needed = words_needed(passages)
    if not needed:
        st.warning("This part has no paragraphs of prose long enough to rewrite.")
        return

    # Read here, not at import, so the limit follows the configuration module.
    from config import UNCHARGED_REWRITES_PER_HOUR

    # The words are reserved before anything is sent, so a rewrite that cannot be paid for
    # costs nothing. The balance is read first only to refuse an obvious shortfall without a
    # write; the reservation is what holds the words. The ledger reason holds counts only:
    # section titles come from the manuscript.
    email = current_email()
    try:
        store = account_store()
        # Requests that end with nothing charged still cost the service tokens, so an account
        # may make only so many an hour. The count comes from the usage table and survives a
        # reload (ACC-7).
        limit = UNCHARGED_REWRITES_PER_HOUR
        if limit and store.uncharged_rewrites(email) >= limit:
            st.warning(
                f"Rewriting is paused for your account for up to an hour: {limit:,} requests "
                "in the past hour ended with no words charged, which is the most we allow. "
                "No words have been used. Please try again later."
            )
            return
        balance = store.balance(email)
        if needed > balance:
            raise InsufficientBalance(needed, balance)
        reservation = store.reserve(email, needed, f"Rewrite ({needed:,} words)")
    except DatabaseUnavailable:
        st.warning(
            "Your account cannot be reached just now, so rewriting is paused. "
            "The checks still work."
        )
        return
    except InsufficientBalance as exc:
        st.warning(
            f"This part is about {needed:,} words and you have {exc.available:,} left. "
            "Choose a shorter part, or add words from the menu at the top right."
        )
        return

    settled = False

    def settle(used: int) -> int | None:
        nonlocal settled
        settled = True
        remaining = return_reserved_words(store, email, reservation, used)
        if remaining is None and used < reservation.words:
            st.caption(RESERVED_NOT_RETURNED)
        return remaining

    try:
        _rewrite_with_reservation(
            passages, was_cut, section, settle, email=email, needed=needed, tone=tone,
            audience=audience, amount=amount, temperature=temperature,
            instruction=instruction, latex=latex,
        )
    finally:
        if not settled:  # an unexpected error: every reserved word goes back
            settle(0)


def _rewrite_with_reservation(
    passages: list[tuple[str, bool]],
    was_cut: bool,
    section: str,
    settle,
    *,
    email: str,
    needed: int,
    tone: str,
    audience: str,
    amount: str,
    temperature: float,
    instruction: str,
    latex: bool,
) -> None:
    """The part of ``run_rewrite`` that runs while ``needed`` words are reserved.

    ``settle(used)`` returns the unused words and gives the new balance (``None`` if the
    database could not be reached).
    """
    # Only counts and short fixed labels are recorded: never the text, the section's name or
    # an error message.
    analytics.track(
        "rewrite_attempt", email, words=needed, passages=len(passages), tone=tone,
        amount=amount, model=OPENAI_MODEL, cut=was_cut,
    )
    progress = st.progress(0.0, text="Rewriting...")
    try:
        items = rewrite_passages(
            passages,
            tone=tone,
            audience=REWRITE_AUDIENCES[audience],
            instruction=instruction,
            temperature=temperature,
            model=OPENAI_MODEL,
            latex=latex,
            allowance=needed,
            on_progress=lambda done, total: progress.progress(
                done / total, text=f"Rewritten {done} of {total} paragraphs"
            ),
        )
    except RewriteError as exc:
        progress.empty()
        settle(0)
        LOGGER.warning("Rewrite did not start: %s", exc.kind)
        analytics.track(
            "rewrite_failed", email, error=exc.kind, words=needed, model=OPENAI_MODEL,
            amount=amount,
        )
        if exc.kind == "credit":
            st.warning("You do not have enough words left for this part.")
        else:
            st.error(REWRITE_UNAVAILABLE if exc.kind == "unavailable" else REWRITE_FAILED)
        if DEV_MODE:
            st.caption(f"Developer detail: {md_text(exc)}")
        return
    progress.empty()

    usage = rewrite_usage(items, OPENAI_MODEL)
    failures = [item.failure for item in items if item.failure]
    if (
        not usage.passages_rewritten
        and not usage.passages_unchanged
        and set(failures) <= REWRITE_SERVICE_FAILURES
    ):
        settle(0)
        LOGGER.warning("Rewrite failed: %s", ", ".join(sorted(set(failures))))
        # Requests that failed or were rejected still cost tokens, so the cost is recorded.
        if usage.requests:
            analytics.record_usage(
                email, 0, usage.model, usage.input_tokens, usage.output_tokens,
                usage.cost_micro_usd,
            )
        analytics.track(
            "rewrite_failed", email,
            error="unavailable" if "unavailable" in failures else min(failures, default="none"),
            words=needed, failed=usage.passages_failed, model=usage.model, amount=amount,
            cost_micro_usd=usage.cost_micro_usd,
        )
        st.error(REWRITE_UNAVAILABLE if "unavailable" in failures else REWRITE_FAILED)
        if DEV_MODE and failures:
            detail = next(item.error for item in items if item.failure)
            st.caption(f"Developer detail: {md_text(detail)}")
        return

    # Only rewrites that passed the checks and changed their paragraph are charged; the words
    # reserved for failed, rejected and unchanged passages go back now.
    charged = min(usage.words_charged, needed)
    remaining = settle(charged)
    analytics.record_usage(
        email, charged, usage.model, usage.input_tokens, usage.output_tokens,
        usage.cost_micro_usd,
    )
    analytics.track(
        "rewrite_ok", email, words_charged=charged, paragraphs=usage.passages_rewritten,
        failed=usage.passages_failed, cut=was_cut, model=usage.model, amount=amount,
        input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
        cost_micro_usd=usage.cost_micro_usd,
    )
    notes = []
    if was_cut:
        notes.append(
            f"This part is longer than one rewrite covers ({REWRITE_MAX_CHARS:,} characters or "
            f"{REWRITE_MAX_WORDS_PER_REQUEST:,} words), so only the beginning was rewritten."
        )
    if failures:
        count = len(failures)
        notes.append(
            f"{count} {'paragraph was' if count == 1 else 'paragraphs were'} kept as written "
            "and not charged."
        )
    if usage.passages_unchanged:
        count = usage.passages_unchanged
        subject = "paragraph needed" if count == 1 else "paragraphs needed"
        verb = "was" if count == 1 else "were"
        notes.append(f"{count} {subject} no changes and {verb} not charged.")
    if "unavailable" in failures:
        notes.append("Rewriting became temporarily unavailable part of the way through.")
    elif "stopped" in failures:
        notes.append("The rewriting service stopped responding part of the way through.")
    if remaining is not None:
        notes.append(f"{charged:,} words used; {remaining:,} left.")
    else:
        notes.append(f"{charged:,} words used; your balance could not be updated just now.")
    st.session_state.rewrite_items = items
    st.session_state.rewrite_accepted = [item.changed for item in items]
    st.session_state.rewrite_section = section
    st.session_state.rewrite_note = " ".join(notes)
    st.session_state.rewrite_run += 1


def render_rewrite_review() -> None:
    """Show each rewritten paragraph with a choice to use it or keep the original."""
    items = st.session_state.rewrite_items
    accepted = st.session_state.rewrite_accepted
    changed = [index for index, item in enumerate(items) if item.changed]

    st.divider()
    st.html(
        f'<div class="group-title">{escape(st.session_state.rewrite_section)}: '
        f"{len(changed)} of {len(items)} paragraphs have suggested changes</div>"
    )
    if st.session_state.rewrite_note:
        st.info(st.session_state.rewrite_note)
    not_rewritten = [item for item in items if item.failure]
    if not_rewritten:
        count = len(not_rewritten)
        with st.expander(
            f"{count} {'paragraph was' if count == 1 else 'paragraphs were'} not rewritten"
        ):
            for item in not_rewritten:
                words = item.original.split()
                opening = escape(" ".join(words[:12])) + ("&hellip;" if len(words) > 12 else "")
                st.html(
                    f'<div class="note">&ldquo;{opening}&rdquo;: {escape(item.reason)}.</div>'
                )
    if not changed:
        st.write("The rewrite made no changes to this part.")
        return

    all_col, none_col, view_col = st.columns([0.24, 0.24, 0.52], vertical_alignment="center")
    with all_col:
        st.button(
            "Use all rewrites", on_click=set_all_decisions, args=(True,), use_container_width=True
        )
    with none_col:
        st.button(
            "Keep all my text", on_click=set_all_decisions, args=(False,), use_container_width=True
        )
    with view_col:
        mark_changes = st.toggle("Mark the changes (red removed, green added)", value=True)

    for number, index in enumerate(changed, start=1):
        item = items[index]
        key = f"decision_{st.session_state.rewrite_run}_{index}"
        with st.container(border=True):
            head_col, choice_col = st.columns([0.45, 0.55], vertical_alignment="center")
            with head_col:
                st.html(f'<div class="panel-label">Paragraph {number} of {len(changed)}</div>')
            with choice_col:
                st.radio(
                    f"Decision for paragraph {number}",
                    [USE_REWRITE, KEEP_ORIGINAL],
                    index=0 if accepted[index] else 1,
                    key=key,
                    horizontal=True,
                    label_visibility="collapsed",
                    on_change=set_decision,
                    args=(index, key),
                )
            if mark_changes:
                st.html(
                    f'<div class="text-panel">{diff_highlight(item.original, item.rewrite)}</div>'
                )
            else:
                original_col, rewrite_col = st.columns(2)
                with original_col:
                    text_panel("Your text", escape(item.original))
                with rewrite_col:
                    text_panel("Suggested rewrite", escape(item.rewrite))

    used = sum(accepted[index] for index in changed)
    st.caption(
        f"Using {used} of {len(changed)} rewrites. A rewrite can shift meaning: check numbers, "
        "claims and technical terms before you use it."
    )
    st.button("Next: download your documents", type="primary", on_click=go_to, args=(STEPS[2],))


def render_improve_step() -> None:
    """Render rewrite controls and the paragraph-by-paragraph review."""
    st.html(
        '<h2 class="group-title">Ask for clearer wording</h2>'
        '<div class="note">Choose a part of the manuscript and how far the rewrite may go. '
        "It is rewritten paragraph by paragraph, and you decide which rewrites to use.</div>"
    )

    if not current_email():
        with st.container(border=True):
            st.html(
                '<div class="panel-label">An example of how a rewrite is shown</div>'
                f'<div class="text-panel">{diff_highlight(EXAMPLE_ORIGINAL, EXAMPLE_REWRITE)}</div>'
                '<div class="note example-caption">Red is removed and green is added. This '
                "sentence is from our sample paper. For your manuscript you choose, paragraph "
                "by paragraph, whether to use each rewrite.</div>"
            )
        st.html(
            '<div class="cta"><b>Sign in to ask for a rewrite.</b> New accounts start with '
            f"{FREE_TRIAL_WORDS:,} free words. "
            "Your manuscript stays open while you sign in. "
            "You can download the report without an account.</div>"
        )
        sign_in_col, skip_col, _ = st.columns([0.3, 0.3, 0.4])
        with sign_in_col:
            if st.button("Sign in to continue", type="primary", use_container_width=True):
                start_sign_in()
        with skip_col:
            st.button(
                "Go to the downloads",
                on_click=go_to,
                args=(STEPS[2],),
                use_container_width=True,
            )
        return

    choices = rewrite_choices()
    part_col, tone_col, audience_col = st.columns(3)
    with part_col:
        part = st.selectbox("Which part?", list(choices))
    with tone_col:
        tone = st.selectbox("Tone", ["Neutral", "Formal", "Assertive"])
    with audience_col:
        audience = st.selectbox("Who is the reader?", list(REWRITE_AUDIENCES))
    amount = st.select_slider(
        "How much should we change?", options=list(REWRITE_AMOUNTS), value="Moderate"
    )
    st.caption(REWRITE_AMOUNTS[amount][1])

    try:
        balance = account_store().balance(current_email())
    except Exception as exc:
        LOGGER.error("Could not read the word balance (%s)", type(exc).__name__)
        st.error(SERVICE_MESSAGES["accounts"])
        return
    needed = words_to_charge(choices[part])
    st.caption(
        f"This part has about {needed:,} words, and you have {balance:,} words left. "
        "A rewrite uses one word for each word it rewrites."
    )
    if needed > balance:
        st.warning(
            "You may not have enough words for the whole of this part. Choose a shorter part, "
            "or add words from the account menu at the top right."
        )

    run = st.button("Suggest a rewrite", type="primary")
    notes = ["This sends the chosen part to OpenAI. Nothing else leaves the app."]
    if st.session_state.is_latex:
        notes.append(
            "Each rewrite is checked: a paragraph whose citations, numbers, equations or "
            "labels would change is kept as written and not charged."
        )
    if len(choices[part]) > REWRITE_MAX_CHARS or needed > REWRITE_MAX_WORDS_PER_REQUEST:
        notes.append(
            f"One rewrite covers {REWRITE_MAX_CHARS:,} characters or "
            f"{REWRITE_MAX_WORDS_PER_REQUEST:,} words (about six pages); a longer part is "
            "rewritten from its beginning."
        )
    st.caption(" ".join(notes))

    if run:
        try:
            run_rewrite(part, choices[part], tone, audience, amount)
        except Exception as exc:
            # An error from the rewrite can quote the manuscript, so only its type is logged.
            LOGGER.error("The rewrite failed (%s)", type(exc).__name__)
            st.error(SERVICE_MESSAGES["rewrite"])
    if st.session_state.rewrite_items:
        render_rewrite_review()


def render_example_download(stem: str) -> None:
    """For the sample paper: the Word file a rewrite produces, built from the worked example."""
    example = [RewriteItem(EXAMPLE_ORIGINAL, EXAMPLE_REWRITE)]
    docx = build_download(
        generate_tracked_changes_docx, f"{SAMPLE_NAME}: example rewrite", example, [True]
    )
    if docx is None:
        return
    st.caption(
        "To see what a rewrite gives you, download an example. It holds one sentence from the "
        "sample paper with a suggested rewrite as tracked changes. We wrote the rewrite for "
        "this example; no AI service was used."
    )
    st.download_button(
        "Download an example (Word)",
        docx,
        file_name=f"{stem}_example_tracked_changes.docx",
        mime=DOCX_MIME,
        use_container_width=True,
    )


def build_download(builder, *args) -> bytes | None:
    """Build a downloadable file, or return ``None`` and log the failure."""
    try:
        return builder(*args)
    except Exception as exc:
        # The error can quote the manuscript, so only its type is logged.
        LOGGER.error(
            "Could not build %s (%s)", getattr(builder, "__name__", "a download"),
            type(exc).__name__,
        )
        return None


def render_export_step() -> None:
    """The downloads, then a way to start again with another manuscript."""
    render_export_cards()
    st.html(
        '<div class="next-doc">Finished with this one? Nothing is kept, so download what you '
        "need first.</div>"
    )
    st.button("Check another manuscript", on_click=reset_document)


def render_export_cards() -> None:
    """Render the report and rewrite downloads."""
    findings = st.session_state.findings
    summary = st.session_state.citation_summary
    items = st.session_state.rewrite_items
    accepted = st.session_state.rewrite_accepted
    rewrite_text = accepted_rewrite()
    name = st.session_state.file_name
    stem = Path(name).stem.replace(" ", "_").lower() or "manuscript"

    report_col, rewrite_col = st.columns(2, gap="medium")
    with report_col, st.container(border=True, key="export_report"):
        st.html(
            '<div class="tool-title">The report</div>'
            '<div class="tool-text">Every finding, most serious first, with the sentence it '
            "refers to and what to do about it, plus the results of any extra checks you ran. "
            "Share it with a supervisor or co-author.</div>"
            f'<div class="tool-status">{len(findings)} '
            f'{"finding" if len(findings) == 1 else "findings"} &middot; PDF</div>'
        )
        include_rewrite = False
        if rewrite_text:
            include_rewrite = st.checkbox("Include the rewritten section", value=False)
        report_rewrite = rewrite_text if include_rewrite else None
        pdf = build_download(generate_report_pdf, name, findings, summary, report_rewrite)
        if pdf is None:
            st.error(
                "We could not build the PDF. The Markdown version below has the same content; "
                "if that does not help, try again after reloading the page."
            )
        else:
            st.download_button(
                "Download the report (PDF)",
                pdf,
                file_name=f"{stem}_scholarfix_report.pdf",
                mime="application/pdf",
                type="primary",
                use_container_width=True,
            )
        st.download_button(
            "Or download it as Markdown",
            generate_markdown_report(name, findings, summary, report_rewrite),
            file_name=f"{stem}_scholarfix_report.md",
            mime="text/markdown",
            type="tertiary",
        )

    with rewrite_col, st.container(border=True, key="export_rewrite"):
        if not rewrite_text:
            st.html(
                '<div class="tool-title">Your rewrite</div>'
                '<div class="tool-text">Ask for a rewrite in step 2 (this needs an account). '
                "You can then download it as a Word document with tracked changes and accept or "
                "reject each change in Word.</div>"
                '<div class="tool-status">No rewrite yet</div>'
            )
            st.button(
                "Go to step 2", on_click=go_to, args=(STEPS[1],), use_container_width=True
            )
            if is_sample():
                render_example_download(stem)
            return

        section = st.session_state.rewrite_section
        section_stem = f"{stem}_{section.replace(' ', '_').lower()}"
        used = sum(accepted)
        st.html(
            f'<div class="tool-title">Your rewrite: {escape(section)}</div>'
            '<div class="tool-text">The section with your chosen rewrites as Word tracked '
            "changes, so you accept or reject each change in Word. This is the section only, "
            "as text.</div>"
            f'<div class="tool-status">{used} rewritten '
            f'{"paragraph" if used == 1 else "paragraphs"} in use &middot; '
            "change your choices in step 2</div>"
        )
        docx = build_download(generate_tracked_changes_docx, f"{name}: {section}", items, accepted)
        if docx is None:
            st.error(
                "We could not build the Word file. The revised text below has the same "
                "changes; try the Word file again after reloading the page."
            )
        else:
            st.download_button(
                "Download with tracked changes (Word)",
                docx,
                file_name=f"{section_stem}_tracked_changes.docx",
                mime=DOCX_MIME,
                type="primary",
                use_container_width=True,
            )
        extension = "tex" if st.session_state.is_latex else "txt"
        st.download_button(
            "Download the revised LaTeX (.tex)"
            if st.session_state.is_latex
            else "Download the revised text",
            rewrite_text + "\n",
            file_name=f"{section_stem}_revised.{extension}",
            mime="text/plain",
            use_container_width=True,
        )
        if st.session_state.is_latex:
            original = final_text(items, [False] * len(items))
            diff = "".join(
                difflib.unified_diff(
                    (original + "\n").splitlines(keepends=True),
                    (rewrite_text + "\n").splitlines(keepends=True),
                    fromfile=f"{section_stem}_original.tex",
                    tofile=f"{section_stem}_revised.tex",
                )
            )
            st.download_button(
                "Or download the changes as a diff",
                diff or "No changes.\n",
                file_name=f"{section_stem}.diff",
                mime="text/plain",
                type="tertiary",
            )
        else:
            st.download_button(
                "Or download the revised text as a PDF",
                generate_clean_rewrite_pdf(
                    rewritten_text=rewrite_text, title=f"{name}: {section}"
                ),
                file_name=f"{section_stem}_revised.pdf",
                mime="application/pdf",
                type="tertiary",
            )


def main() -> None:
    """Run the Streamlit application inside one container, so the sections sit flush."""
    with st.container(key="page"):
        render_app()


def render_app() -> None:
    """Choose and render the page for this run."""
    apply_css()
    init_monitoring(SENTRY_DSN, APP_ENV)
    page = st.query_params.get("page")
    if page in LEGAL_PAGES:
        render_legal_page(page)
        return

    # Settings that would lose money or data stop a production app; values are never shown.
    problems = (
        startup_problems(auth_configured(), auth_cookie_secret())
        if IS_PRODUCTION
        else startup_problems()
    )
    if problems:
        st.error(
            "ScholarFix cannot start because some settings are missing or unsafe:\n\n"
            + "\n".join(f"- {problem}" for problem in problems)
            if IS_PRODUCTION
            else "Configuration problems:\n\n" + "\n".join(f"- {problem}" for problem in problems)
        )
        if IS_PRODUCTION:
            st.stop()

    init_session_state()
    # Accounts come first, so that analytics has its store before the document is loaded.
    # A failure here never stops the free checks.
    try:
        sync_account()
    except DatabaseUnavailable:
        LOGGER.warning("Account database unavailable; continuing without accounts")
        st.warning(SERVICE_MESSAGES["accounts"])
    except Exception as exc:  # noqa: BLE001 - the page must still load
        LOGGER.error("Account sync failed (%s)", type(exc).__name__)
        st.warning(SERVICE_MESSAGES["accounts"])

    # Back from sign-in: restore the manuscript kept for this browser, once.
    handover_token = handover.token_from_cookies(st.context.cookies)
    if handover_token and not st.session_state.get("handover_checked"):
        st.session_state.handover_checked = True
        st.html(handover.clear_cookie_script(), unsafe_allow_javascript=True)
        document = handover.claim(handover_token)
        if document and not st.session_state.raw_text:
            load_document(*document)

    if page == "admin":
        with st.container(key="sec_admin"):
            render_admin_page(account_store, is_admin(current_email(), ADMIN_EMAILS))
        return

    if page in INFO_PAGES:
        render_info_page(page)
        render_footer()
        return

    if not st.session_state.raw_text:
        render_landing()
        render_footer()
        return

    step = render_workspace_header()
    with st.container(key="sec_work"):
        if step == STEPS[0]:
            render_report_step()
        elif step == STEPS[1]:
            render_improve_step()
        else:
            render_export_step()
    render_footer()


if __name__ == "__main__":
    main()
