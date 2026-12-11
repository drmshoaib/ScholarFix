"""ScholarFix Streamlit application."""

from __future__ import annotations

import logging
from datetime import datetime
from html import escape
from pathlib import Path

import streamlit as st

from config import APP_NAME, ASSETS_DIR, DEV_MODE, OPENAI_MODEL
from feedback.ai_suggestions import RewriteError, suggest_rewording
from feedback.citation_checker import analyse_citations
from feedback.findings import SEVERITIES, SEVERITY_LABELS, build_findings, count_by_severity
from feedback.math_checker import check_math_definitions
from parsers import extract_document
from reports.pdf_generator import generate_clean_rewrite_pdf, generate_report_pdf
from reports.report_generator import generate_markdown_report
from utils.diff_utils import diff_highlight
from utils.sections import extract_section
from utils.text_metrics import readability_metrics

LOGGER = logging.getLogger(__name__)

REWRITE_MAX_CHARS = 3000
SAMPLE_PATH = ASSETS_DIR / "sample_manuscript.tex"
SAMPLE_NAME = "Sample paper"

STEPS = ["1 · Report", "2 · Improve", "3 · Export"]

# Customer-facing labels mapped to what the rewrite helper needs.
REWRITE_PARTS = {
    "Abstract": "abstract",
    "Introduction": "introduction",
    "Start of the document": "full",
}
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

st.set_page_config(page_title=APP_NAME, layout="wide", initial_sidebar_state="collapsed")


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


def init_session_state() -> None:
    """Initialise Streamlit session state keys."""
    defaults = {
        "user": None,
        "file_name": None,
        "raw_text": "",
        "check_text": "",
        "math_issues": [],
        "findings": [],
        "citation_summary": [],
        "bib_name": None,
        "bib_text": "",
        "suggestion": "",
        "rewrite_source": "",
        "rewrite_note": "",
        "last_step": STEPS[0],
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def refresh_findings() -> None:
    """Recompute the findings from the current document and .bib file."""
    report = analyse_citations(st.session_state.check_text, st.session_state.bib_text)
    st.session_state.citation_summary = report.summary
    st.session_state.findings = build_findings(
        st.session_state.raw_text, report, st.session_state.math_issues
    )


def load_document(name: str, data: bytes, label: str | None = None) -> bool:
    """Extract and check a document. Returns ``False`` if it could not be read."""
    try:
        raw_text, check_text = extract_document(name, data)
    except Exception:
        LOGGER.exception("File extraction failed for %s", name)
        st.error(
            f"We could not read {name}. Check that the file opens on your computer, "
            "or try the Word or LaTeX version of the manuscript."
        )
        return False

    raw_text = raw_text.strip()
    if not raw_text:
        st.warning(
            f"We found no text in {name}. A scanned PDF contains only images; "
            "upload the Word or LaTeX version instead."
        )
        return False

    st.session_state.file_name = label or name
    st.session_state.raw_text = raw_text
    st.session_state.check_text = check_text
    st.session_state.math_issues = check_math_definitions(check_text)
    st.session_state.bib_name = None
    st.session_state.bib_text = ""
    st.session_state.suggestion = ""
    st.session_state.rewrite_source = ""
    st.session_state.rewrite_note = ""
    st.session_state.last_step = STEPS[0]
    st.session_state.pop("step_choice", None)
    refresh_findings()
    return True


def reset_document() -> None:
    """Return to the landing page."""
    st.session_state.file_name = None
    st.session_state.raw_text = ""
    st.session_state.check_text = ""


def go_to(step: str) -> None:
    """Move to another step of the flow (button callback)."""
    st.session_state.step_choice = step


def remove_bib() -> None:
    """Stop checking against the uploaded .bib file (button callback)."""
    st.session_state.bib_name = None
    st.session_state.bib_text = ""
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


def text_panel(label: str, body_html: str) -> None:
    """Render a labelled block of already-escaped manuscript text."""
    st.html(
        f'<div class="panel-label">{escape(label)}</div>'
        f'<div class="text-panel">{body_html}</div>'
    )


def render_footer() -> None:
    """Render the footer."""
    st.html(
        f"<footer>&copy; {datetime.now().year} {escape(APP_NAME)} &middot; "
        "Automated checks support your own review; they do not replace it.</footer>"
    )


def ensure_authenticated() -> None:
    """Gate the app behind Firebase unless local development mode is enabled."""
    if DEV_MODE:
        st.session_state.user = {"email": None}
        return

    from auth import verify_firebase_token
    from signin_component import google_login_component

    if st.session_state.user:
        return

    st.html(f'<div class="brand">{escape(APP_NAME)}</div>')
    st.html('<div class="hero-title">Sign in to continue</div>')

    google_login_component()
    token = st.text_input(
        "Firebase token",
        type="password",
        key="firebase-token",
        label_visibility="collapsed",
    )

    if token:
        user_info = verify_firebase_token(token)
        if user_info:
            st.session_state.user = user_info
            st.rerun()
        else:
            st.error("That sign-in did not work or has expired. Please try again.")

    st.stop()


# ---------------------------------------------------------------------------
# Landing page
# ---------------------------------------------------------------------------


def render_landing() -> None:
    """Explain the product and take the first upload."""
    st.html(f'<div class="brand">{escape(APP_NAME)}</div>')

    pitch, upload = st.columns([0.56, 0.44], gap="large")
    with pitch:
        st.html(
            '<div class="hero-title">Find the problems in your manuscript '
            "before a reviewer does.</div>"
            '<div class="hero-text">Upload a draft paper or thesis chapter. ScholarFix checks '
            "your citations against your reference list, shows you the sentences that are hard "
            "to read, and suggests clearer wording. The report is ready in seconds.</div>"
        )
    with upload:
        with st.container(border=True):
            uploaded_file = st.file_uploader(
                "Upload your manuscript",
                type=["pdf", "docx", "tex"],
                help="PDF, Word (.docx) or LaTeX (.tex), up to 25 MB.",
            )
            st.caption("PDF, Word or LaTeX. Nothing is saved; see the privacy note below.")
            try_sample = st.button(
                "Or try it with a sample paper",
                use_container_width=True,
                disabled=not SAMPLE_PATH.exists(),
            )

    if uploaded_file and load_document(uploaded_file.name, uploaded_file.getvalue()):
        st.rerun()
    if try_sample and load_document(SAMPLE_PATH.name, SAMPLE_PATH.read_bytes(), SAMPLE_NAME):
        st.rerun()

    st.html('<div class="section-title">What you get</div>')
    cards = [
        (
            "A citation and reference check",
            "Citations with no reference, references you never cite, gaps in the numbering and "
            "duplicate entries. Add your .bib file and every cited key is checked, with likely "
            "typos pointed out.",
        ),
        (
            "The sentences to fix first",
            "Overlong sentences, repeated words and undefined acronyms, each quoted from your "
            "text with the section it comes from, ordered by how much they matter.",
        ),
        (
            "Clearer wording on request",
            "Choose a section and how much to change. You see the suggestion beside your "
            "original, with every change marked, and decide what to keep.",
        ),
    ]
    for column, (title, text) in zip(st.columns(3, gap="medium"), cards, strict=True):
        with column:
            st.html(
                f'<div class="card"><div class="card-title">{escape(title)}</div>'
                f'<div class="card-text">{escape(text)}</div></div>'
            )

    st.html('<div class="section-title">How it works</div>')
    steps = [
        ("Upload", "Add your manuscript. The checks start straight away."),
        ("Read the report", "Work through the findings, most serious first."),
        ("Improve and export", "Ask for a rewrite if you want one, then download the report."),
    ]
    for index, (column, (title, text)) in enumerate(
        zip(st.columns(3, gap="medium"), steps, strict=True), start=1
    ):
        with column:
            st.html(
                f'<div class="card"><div class="step-number">{index}</div>'
                f'<div class="card-title">{escape(title)}</div>'
                f'<div class="card-text">{escape(text)}</div></div>'
            )

    st.html(
        '<div class="privacy"><b>Your manuscript stays yours.</b><br>'
        "The checks run inside this app. Your file is held in memory for your session and is "
        "not saved; closing the tab discards it.<br>"
        "Text leaves the app only if you ask for a rewrite. The passage you choose, up to "
        f"{REWRITE_MAX_CHARS:,} characters, is then sent to OpenAI to produce the suggestion."
        "<br>ScholarFix is an automated check of the writing and references. It does not "
        "judge whether the science is correct.</div>"
    )


# ---------------------------------------------------------------------------
# Workspace
# ---------------------------------------------------------------------------


def render_workspace_header() -> str:
    """Render the document bar and step navigation; return the current step."""
    metrics = readability_metrics(st.session_state.raw_text)
    name_col, action_col = st.columns([0.72, 0.28], vertical_alignment="bottom")
    with name_col:
        st.html(
            f'<div class="brand">{escape(APP_NAME)}</div>'
            f'<div class="doc-name">{escape(st.session_state.file_name)}</div>'
            f'<div class="doc-meta">{metrics["words"]:,} words &middot; '
            f'{metrics["sentences"]:,} sentences &middot; '
            f'{metrics["avg_sentence_len"]} words per sentence on average</div>'
        )
    with action_col:
        st.button("Check another document", on_click=reset_document, use_container_width=True)

    if st.session_state.get("step_choice") is None:
        st.session_state.step_choice = st.session_state.last_step
    choice = st.segmented_control(
        "Step", STEPS, key="step_choice", label_visibility="collapsed"
    )
    step = choice or st.session_state.last_step
    st.session_state.last_step = step
    return step


def render_finding(finding) -> None:
    """Render one finding as a card."""
    parts = [
        f'<div class="finding finding-{finding.severity}">',
        f'<span class="finding-title">{escape(finding.title)}</span>',
        f'<span class="finding-category">{escape(finding.category)}</span>',
    ]
    if finding.detail:
        parts.append(f'<div class="finding-detail">{escape(finding.detail)}</div>')
    for quote in finding.quotes:
        location = (
            f'<span class="finding-location">{escape(quote.location)}</span>'
            if quote.location
            else ""
        )
        parts.append(f'<div class="finding-quote">{escape(quote.text)}{location}</div>')
    if finding.suggestion:
        parts.append(
            f'<div class="finding-action"><b>What to do:</b> {escape(finding.suggestion)}</div>'
        )
    parts.append("</div>")
    st.html("".join(parts))


def render_bib_control() -> None:
    """Let the author check citations against a .bib file."""
    with st.expander("Check citations against your BibTeX file", expanded=False):
        if st.session_state.bib_name:
            st.write(f"Checking against **{st.session_state.bib_name}**.")
            st.button("Remove this file", on_click=remove_bib)
            return

        bib_file = st.file_uploader(
            "Upload the .bib file used by this manuscript",
            type=["bib"],
            help="Every cited key is checked against the file.",
        )
        if bib_file:
            st.session_state.bib_name = bib_file.name
            st.session_state.bib_text = bib_file.getvalue().decode("utf-8", errors="replace")
            refresh_findings()
            st.rerun()


def render_report_step() -> None:
    """Render the prioritised findings."""
    findings = st.session_state.findings
    counts = count_by_severity(findings)

    for column, severity in zip(st.columns(3), SEVERITIES, strict=True):
        with column:
            st.html(
                f'<div class="metric-card metric-{severity}">'
                f'<div class="metric-label">{escape(SEVERITY_LABELS[severity])}</div>'
                f'<div class="metric-value">{counts[severity]}</div></div>'
            )

    if st.session_state.citation_summary:
        lines = "<br>".join(escape(line) for line in st.session_state.citation_summary)
        st.html(f'<div class="note">{lines}</div>')
    render_bib_control()

    if not findings:
        st.html(
            '<div class="all-clear"><b>No issues found.</b> The automated checks found nothing '
            "to flag. They cover citations, sentence length, repeated words and acronyms; a "
            "careful read is still worth your time.</div>"
        )

    for severity in SEVERITIES:
        group = [finding for finding in findings if finding.severity == severity]
        if not group:
            continue
        st.html(f'<div class="group-title">{escape(SEVERITY_LABELS[severity])}</div>')
        for finding in group:
            render_finding(finding)

    with st.expander("See the text we read from your document"):
        st.caption(
            "If this does not look like your manuscript, the file did not convert cleanly "
            "and the findings above may be unreliable."
        )
        st.text_area(
            "Extracted text",
            st.session_state.raw_text[:6000],
            height=280,
            disabled=True,
            label_visibility="collapsed",
        )

    st.button("Next: improve the writing", type="primary", on_click=go_to, args=(STEPS[1],))


def render_improve_step() -> None:
    """Render rewrite controls and the suggestion."""
    st.html(
        '<div class="group-title">Ask for clearer wording</div>'
        '<div class="note">Choose a part of the manuscript and how far the rewrite may go. '
        f"One request covers up to {REWRITE_MAX_CHARS:,} characters, about one page.</div>"
    )

    part_col, tone_col, audience_col = st.columns(3)
    with part_col:
        part = st.selectbox("Which part?", list(REWRITE_PARTS))
    with tone_col:
        tone = st.selectbox("Tone", ["Neutral", "Formal", "Assertive"])
    with audience_col:
        audience = st.selectbox("Who is the reader?", list(REWRITE_AUDIENCES))
    amount = st.select_slider(
        "How much should we change?", options=list(REWRITE_AMOUNTS), value="Moderate"
    )
    st.caption(REWRITE_AMOUNTS[amount][1])

    run = st.button("Suggest a rewrite", type="primary")
    st.caption("This sends the chosen passage to OpenAI. Nothing else leaves the app.")

    if run:
        scope = REWRITE_PARTS[part]
        temperature, instruction = REWRITE_AMOUNTS[amount]
        source, found = extract_section(
            st.session_state.raw_text, scope, max_chars=REWRITE_MAX_CHARS
        )
        try:
            with st.spinner("Writing your suggestion..."):
                rewrite = suggest_rewording(
                    source,
                    scope=scope,
                    tone=tone,
                    audience=REWRITE_AUDIENCES[audience],
                    model=OPENAI_MODEL,
                    max_chars=REWRITE_MAX_CHARS,
                    temperature=temperature,
                    instruction=instruction,
                )
        except RewriteError as exc:
            st.error("We could not produce a rewrite just now. Please try again in a moment.")
            if DEV_MODE:
                st.caption(f"Developer detail: {exc}")
        else:
            st.session_state.suggestion = rewrite
            st.session_state.rewrite_source = source
            st.session_state.rewrite_note = (
                ""
                if found
                else f"We could not find a heading for the {part.lower()}, so this rewrite "
                "covers the start of the document."
            )

    suggestion = st.session_state.suggestion
    source = st.session_state.rewrite_source
    if not suggestion:
        return

    st.divider()
    if st.session_state.rewrite_note:
        st.info(st.session_state.rewrite_note)

    show_changes = st.toggle("Mark the changes", value=True)
    if show_changes:
        text_panel(
            "Your text with the changes marked (red removed, green added)",
            diff_highlight(source, suggestion),
        )
    else:
        original_col, rewrite_col = st.columns(2)
        with original_col:
            text_panel("Your text", escape(source))
        with rewrite_col:
            text_panel("Suggested rewrite", escape(suggestion))

    st.caption(
        "A rewrite can shift meaning. Check every change, especially numbers, claims and "
        "technical terms, before you use it."
    )
    st.button("Next: download your report", type="primary", on_click=go_to, args=(STEPS[2],))


def render_export_step() -> None:
    """Render the report downloads."""
    findings = st.session_state.findings
    summary = st.session_state.citation_summary
    suggestion = st.session_state.suggestion
    name = st.session_state.file_name
    stem = Path(name).stem.replace(" ", "_").lower() or "manuscript"

    st.html('<div class="group-title">Your report</div>')
    include_rewrite = False
    if suggestion:
        include_rewrite = st.checkbox("Include the suggested rewrite", value=True)
    else:
        st.caption("The report lists every finding. Ask for a rewrite first to include one.")
    rewrite = suggestion if include_rewrite else None

    pdf_col, markdown_col = st.columns(2)
    with pdf_col:
        st.download_button(
            "Download the report (PDF)",
            generate_report_pdf(name, findings, summary, rewrite),
            file_name=f"{stem}_scholarfix_report.pdf",
            mime="application/pdf",
            type="primary",
            use_container_width=True,
        )
    with markdown_col:
        st.download_button(
            "Download as Markdown",
            generate_markdown_report(name, findings, summary, rewrite),
            file_name=f"{stem}_scholarfix_report.md",
            mime="text/markdown",
            use_container_width=True,
        )

    if not suggestion:
        return

    st.html('<div class="group-title">Your rewrite</div>')
    text_col, clean_col = st.columns(2)
    with text_col:
        st.download_button(
            "Download the rewrite (text)",
            suggestion,
            file_name=f"{stem}_rewrite.txt",
            mime="text/plain",
            use_container_width=True,
        )
    with clean_col:
        st.download_button(
            "Download the rewrite (PDF)",
            generate_clean_rewrite_pdf(rewritten_text=suggestion, title=f"Rewrite: {name}"),
            file_name=f"{stem}_rewrite.pdf",
            mime="application/pdf",
            use_container_width=True,
        )


def main() -> None:
    """Run the Streamlit application."""
    apply_css()
    init_session_state()
    ensure_authenticated()

    if not st.session_state.raw_text:
        render_landing()
        render_footer()
        return

    step = render_workspace_header()
    if step == STEPS[0]:
        render_report_step()
    elif step == STEPS[1]:
        render_improve_step()
    else:
        render_export_step()
    render_footer()


if __name__ == "__main__":
    main()
