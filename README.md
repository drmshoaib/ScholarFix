# ScholarFix / RedPen MVP
## Client-facing academic manuscript review, rewrite, and export assistant

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests: 942 passed, 63 skipped](https://img.shields.io/badge/tests-942%20passed%2C%2063%20skipped-brightgreen.svg)](tests/)
[![Streamlit](https://img.shields.io/badge/streamlit-app-FF4B4B.svg)](https://streamlit.io/)

ScholarFix is a Streamlit MVP for academic authors, editors, research groups, and education teams
that need a fast, explainable way to review draft manuscripts before submission. It accepts PDF,
DOCX, and LaTeX uploads, extracts manuscript text, checks readability, highlights citation and math
notation signals, supports AI-assisted rewriting, and exports client-ready feedback packs.

The product is intentionally positioned as a **writing support and review workflow**, not an
automated referee, proof of correctness, or substitute for academic judgment. Deterministic checks
surface issues to review; AI rewrites are drafting aids that authors should verify before use.

![ScholarFix logo](assets/logo.png)

## Client Value

ScholarFix helps turn a manuscript review session into an actionable deliverable:

- A clear upload-to-feedback workflow for PDF, DOCX, and LaTeX drafts.
- Readability and structure signals that help authors see where prose may be difficult to follow.
- Citation checks that reconcile numeric, LaTeX, and author-year citations with the reference list or an uploaded `.bib` file.
- Math-notation prompts that encourage authors to define symbols near first use.
- Configurable rewrite support by section, academic level, and tone.
- Highlighted before/after diff for quick author review.
- PDF and Markdown exports that can be shared with authors, supervisors, or editing clients.

## Visual Overview

![ScholarFix client journey](assets/readme_client_journey.svg)

![ScholarFix review surface](assets/readme_review_surface.svg)

![ScholarFix export pack](assets/readme_export_pack.svg)

## What Clients Can Use It For

| Client need | How ScholarFix helps | Practical output |
| --- | --- | --- |
| First-pass manuscript triage | Extracts text and runs basic checks in one place | Review dashboard and feedback report |
| Academic editing support | Generates rewrite suggestions with tone and level controls | Markdown rewrite and clean PDF draft |
| Research-group internal review | Creates consistent notes for recurring manuscript checks | Downloadable PDF and Markdown reports |
| Student writing support | Makes readability, citations, and notation issues visible | Plain-English observations and action prompts |
| Product or consulting demo | Shows an end-to-end AI workflow with deterministic guardrails | Client-facing Streamlit MVP |

## Product Capabilities

| Area | Current capability | Client-facing value |
| --- | --- | --- |
| Document ingestion | Reads `.pdf`, `.docx`, and `.tex` uploads | Supports common academic drafting formats |
| Text extraction | Shows extracted manuscript preview | Lets reviewers verify the source text before analysis |
| Findings report | Ranks findings as "Fix before submitting", "Worth checking" or "Suggestions" | Tells authors what to fix first, with the sentence quoted |
| Clarity checks | Sentences over 40 words, repeated words, undefined acronyms, long abstracts | Points to specific passages instead of a single score |
| Math review | Detects mathematical notation and prompts definition checks | Encourages clearer variable and equation exposition |
| Citation review | Reconciles numeric, LaTeX, and author-year citations with the reference list | Lists citations with no reference, references never cited, and numbering gaps |
| Reference verification | Looks each reference up in Crossref on request | Flags DOIs that do not exist and references that disagree with the published record |
| Journal requirements | Checks word limits, reference count, required sections and citation style entered by the author | Catches desk-rejection problems before submission |
| BibTeX matching | Checks cited keys against an optional `.bib` upload | Finds missing and duplicate keys, likely typos, and cited entries lacking fields |
| AI rewrite | Rewrites a chosen section paragraph by paragraph, with tone, reader and amount of change | Authors use or decline each paragraph |
| Tracked changes | Exports the accepted rewrites as Word revisions; LaTeX users also get revised `.tex` and a diff | Fits how supervisors, co-authors and editors already review |
| Difference view | Marks word-level insertions and deletions inline, or shows the texts side by side | Makes AI changes auditable for authors |
| Reporting | Builds the findings report as PDF or Markdown | Converts review work into client-ready artifacts |
| Accounts | Sign-in through an OpenID Connect provider such as Google; checks and reports need no account | Authors try the product before signing up |
| Word allowance | Each account has a ledger of words; a rewrite is charged by the words (or, for text with few spaces, the length) of each passage it rewrites, and new accounts get a free allowance of 1,000 words | Pay-per-use without a subscription |
| Payments | Word packs sold through Stripe Checkout; card details never reach the app. A separate webhook service, and a reconciliation script, credit each payment once and remove the unspent words of a refunded pack | A path to charging for rewrites |

## Workflow

```mermaid
flowchart TD
    A["Client uploads PDF, DOCX, or LaTeX manuscript"] --> B["ScholarFix extracts manuscript text"]
    B --> C["Readability and document metrics are calculated"]
    C --> D["Math notation and citation checks run"]
    D --> E["Reviewer inspects findings and extracted text"]
    E --> F["Optional AI rewrite is generated by section, tone, and level"]
    F --> G["Token-level diff highlights changed wording"]
    G --> H["PDF and Markdown deliverables are exported"]
```

## Example Review Session

1. A client uploads a draft article, thesis chapter, or technical note, or opens the built-in sample paper.
2. The Report step lists the findings, most serious first, each with the quoted passage and a suggested action.
3. The client can add the manuscript's `.bib` file to check every cited key, and can inspect the extracted text.
4. The Improve step rewrites a chosen section paragraph by paragraph, with the changes marked; the client uses or declines each one.
5. The Export step downloads the report as PDF or Markdown, and the rewrite as a Word document with tracked changes.

## Client Deliverables

| Deliverable | File name | Best use |
| --- | --- | --- |
| Report PDF | `<document>_scholarfix_report.pdf` | Client-facing findings report, optionally with the rewrite |
| Markdown report | `<document>_scholarfix_report.md` | GitHub issues, Notion pages, writing logs, or versioned review notes |
| Tracked-changes Word file | `<document>_<section>_tracked_changes.docx` | Accept or reject each change in Word |
| Revised text | `<document>_<section>_revised.txt` or `.tex` | Editable section with the accepted rewrites |
| Revised PDF or diff | `<document>_<section>_revised.pdf`, or `.diff` for LaTeX | Portable draft, or a patch-style view of the changes |

Generated reports are user artifacts and are ignored by default in `.gitignore`. Do not commit
private manuscripts, uploaded PDFs, `.env`, `.streamlit/secrets.toml`, or generated client
deliverables.

## Trust Boundary

ScholarFix is designed to make academic review work more consistent and more inspectable. It does
not guarantee that a manuscript is correct, novel, publishable, or citation-complete.

| Component | What it does | What it does not do |
| --- | --- | --- |
| Citation checker | Matches citations to reference-list entries and BibTeX keys | Verify that a reference is real, correct, or supports the claim |
| Math checker | Prompts users to verify notation definitions | Prove mathematical correctness |
| Readability metrics | Provide directional prose indicators | Replace expert editing judgment |
| AI rewrite | Suggest clearer academic wording | Guarantee factual or disciplinary accuracy |
| PDF export | Packages findings for review | Certify readiness for journal submission |

## Technical Architecture

The app uses a `src`-style support structure around a canonical Streamlit entry point.

```text
redpen_mvp/
|-- app.py                         # Canonical Streamlit app
|-- webhook_app.py                 # Stripe webhook service (Starlette), deployed separately
|-- config.py                      # Settings, start-up checks and limits
|-- accounts/                      # Ledger store (SQLite or PostgreSQL), migrations, sign-in
|-- admin/                         # ?page=admin: funnel, revenue net of refunds, AI cost
|-- analytics/                     # Events without text, optional Sentry, privacy record
|-- billing/                       # Plans, Checkout, one credit path, webhook handling
|-- bibtex/                        # BibTeX parsing and key reconciliation
|-- feedback/                      # Citation, integrity, journal, reference and rewrite checks
|-- handover/                      # Keeps the open manuscript across the sign-in redirect
|-- parsers/                       # PDF, Word and LaTeX readers, quality rating, size limits
|-- reports/                       # PDF, Markdown and tracked-changes Word output
|-- scripts/                       # init_db.py, reconcile_payments.py, benchmark.py
|-- utils/                         # Diff, sections, text metrics
|-- assets/                        # Logo, style, journal profiles, plans, legal pages
|-- tests/                         # The suite (942 passed, 63 skipped here)
|-- docs/                          # Reports, owner checklists, roadmap; see below
|-- .github/workflows/tests.yml    # CI: the suite and ruff, with PostgreSQL 16
|-- archive/                       # Legacy prototype and placeholders
|-- requirements.txt               # The app
|-- requirements-webhook.txt       # The webhook service only
|-- packages.txt                   # System packages for Streamlit Community Cloud
|-- pyproject.toml
`-- .env.example
```

## Implementation Highlights

| Layer | Implementation detail |
| --- | --- |
| Frontend | Streamlit app with a landing page and a Report, Improve, Export flow |
| Parsing | PyMuPDF for PDFs (two-column aware), `python-docx` for DOCX, `pylatexenc` for LaTeX; each extraction is rated good, fair or poor |
| Rewrite | OpenAI chat completion helper with model configured through environment |
| Reporting | Markdown and ReportLab PDF generation from the findings list |
| Diff view | Word-level HTML diff with escaped content for safer rendering |
| Accounts and billing | Ledger in SQLite for development and PostgreSQL for production, with versioned migrations (schema version 5), once-only credits, rewrite words reserved before the OpenAI call, and Stripe Checkout behind a gateway that tests replace |
| Config | `.env` support with a local development account; with `APP_ENV=production` the app and the webhook service refuse to start on missing or unsafe settings |
| Testing | Pytest over every module, the money path and hostile input; GitHub Actions also runs the PostgreSQL cases |

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
streamlit run app.py
```

Add your OpenAI API key to `.env` if you want the rewrite feature:

```text
OPENAI_API_KEY=your_key_here
REDPEN_DEV_MODE=true
```

For local development, `REDPEN_DEV_MODE=true` signs you in as a test account that can add
test words from the account menu. Every visitor shares that account, so never set it on a
deployed app. It is off unless set (`.env.example` sets it to `false`), and it works only when
`APP_BASE_URL` is a localhost address and `APP_ENV` is not `production`; anywhere else it is
ignored with a warning in the log.

## Accounts And Payments

Checks, reports and reference verification are free and need no account. A rewrite needs a
signed-in account and uses one word of its allowance for each word rewritten; a passage that
fails, is rejected or comes back unchanged is not charged. New accounts receive `FREE_TRIAL_WORDS` (1,000 by default), once per email address.

To turn on real sign-in, leave `REDPEN_DEV_MODE` unset, copy `.streamlit/secrets.toml.example` to
`.streamlit/secrets.toml` and fill in an OpenID Connect client (the example is for Google).

To sell word packs:

1. In Stripe, create a Product with a one-off Price for each pack.
2. Put each Price ID in the environment: `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`.
   They override the placeholders in `assets/billing_plans.json`, which holds the number of
   words each pack adds. The price shown to customers is read from Stripe.
3. Set `STRIPE_SECRET_KEY` (a test key, `sk_test_...`, until you are ready to charge) and
   `APP_BASE_URL` in `.env`.
4. For a deployed app, run the webhook service and set `STRIPE_WEBHOOK_SECRET`; see
   `docs/DEPLOYMENT_GUIDE.md`.

The webhook service is a separate small app (`uvicorn webhook_app:app`, installed from
`requirements-webhook.txt`), because a Streamlit script cannot receive requests from Stripe. Point
Stripe at `POST /stripe/webhook`; `GET /health` reports the database and its backend. With
`APP_ENV=production` it refuses to start without `DATABASE_URL` (a PostgreSQL URL) and
`STRIPE_WEBHOOK_SECRET`.

A payment is credited when the customer returns from Stripe, when they press "Refresh my
balance", when Stripe's webhook arrives, or when `scripts/reconcile_payments.py` finds it. Each
payment is credited once, whichever route reaches it first. A refund removes the unspent words of the pack, even if it arrives before the credit. In development the ledger is a SQLite file at
`~/.scholarfix/scholarfix.db` unless `SCHOLARFIX_DB_PATH` says otherwise.

Set `DATABASE_URL` to a PostgreSQL URL (`postgresql://...`, as given by Neon, Supabase or a
similar service) to keep the ledger in PostgreSQL instead. This is required on hosts whose disk
is wiped on restart, such as Streamlit Community Cloud, where it can be set as a top-level secret.
Create the tables with `DATABASE_URL=... python scripts/init_db.py` (`--check` lists pending migrations); the schema is at version 5. On PostgreSQL 15 and later the database role needs `CREATE` on schema `public`. The URL contains the database password, so keep it out of
the repository.

**Before launch:** the privacy notice and terms in `assets/legal/` are drafts that need legal
review. They hold `[OWNER: ...]` placeholders (operator name and address, effective date,
governing law and supervisory authority, refund policy and liability cap); with
`APP_ENV=production` the app will not start until they are filled in. Set `CONTACT_EMAIL` too. The
owner's full list is `docs/MANUAL_ACTIONS_REQUIRED.md`.

## Reproducible Local Workflow

1. Install dependencies from `requirements.txt`.
2. Create `.env` from `.env.example`.
3. Run `streamlit run app.py` from the project root.
4. Upload a PDF, DOCX, or LaTeX manuscript.
5. Review extracted text, readability metrics, math findings, and citation findings.
6. Optionally generate an AI rewrite.
7. Export the report as PDF or Markdown.

## Development Commands

```bash
SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q -rs
python3 -m ruff check .
python3 scripts/benchmark.py
```

The suite gives 942 passed and 63 skipped on a machine with no PostgreSQL server or LibreOffice:
62 skips are the PostgreSQL variants of the ledger and webhook tests, and one is a LibreOffice check.
Set `TEST_DATABASE_URL` to a throwaway PostgreSQL database (its tables are emptied) to run the
PostgreSQL cases. GitHub Actions runs the whole suite against PostgreSQL 16 on every push. The run at
`e4cdcbf` is green: 1004 passed, 1 skipped (the LibreOffice check), lint passing. `ruff` reports six E402 errors in `scripts/benchmark.py`, which set
`sys.path` before importing. Pytest, ruff and httpx are optional development dependencies in `pyproject.toml`.

## Security And Privacy

- `.env` and `.streamlit/secrets.toml` are ignored.
- The account ledger stores email addresses and word counts; it holds no manuscript text and no card details.
- The app sends the chosen section (up to `REWRITE_MAX_WORDS_PER_REQUEST`, 3,000 words by default) to the configured OpenAI model only when a rewrite is requested. No manuscript is stored.
- Deterministic checks run locally over extracted text.
- Reference verification is opt-in and sends the reference list, not the manuscript text, to Crossref.
- Avoid uploading confidential manuscripts unless the deployment environment, data handling process, and API usage policy are appropriate for that material.
- For production deployment, use Streamlit secrets or equivalent secret management.

## Current Limitations

- Citation and math checks are heuristics over extracted text; author-year matching is approximate.
- PDF extraction quality depends on the source PDF structure.
- Reference verification relies on Crossref, which does not index every book, thesis, report or preprint; "not found" means "could not be confirmed".
- Journal profiles are starting points, not the rules of named journals; the author enters the real limits.
- Sign-in and Stripe payments are covered by tests with stand-ins, and the ledger by tests on SQLite and, in CI, on PostgreSQL 16; none has been run against a live provider or the production database yet. An independent review of the finished branch is in `docs/ACCEPTANCE_REVIEW.md`: fifteen of its sixteen issues are fixed and one is partly fixed.
- Rewrite checks reject changed citations, numbers, signs and equations, but numbers of different units may still move past each other within a passage.
- A refund in Stripe removes the refunded pack's unspent words through the webhook (`charge.refunded`); disputes are not handled. There are no subscriptions or invoices in the app.
- SQLite is for development. Production needs `DATABASE_URL` set to a PostgreSQL database, and the app refuses to start in production without it.
- AI rewrites can alter nuance and must be reviewed by the author.
- The tracked-changes Word file contains the rewritten section as plain text; it does not edit the uploaded document in place or keep its formatting.
- The app is not a journal-specific compliance checker.

## Future Extensions

- Tracked changes applied to the uploaded Word file itself, preserving its formatting.
- Section-aware manuscript parsing for abstract, introduction, methods, results, and conclusion.
- Named-journal profiles maintained from published author guidelines.
- Configurable reviewer personas and discipline-specific checklists.
- Batch processing for multiple manuscripts.
- Monthly plans and handling of payment disputes.
- Screenshot gallery from a stabilized hosted deployment.
- Client workspace model for storing review history and export packs.

## Professional Relevance

ScholarFix demonstrates an end-to-end AI product pattern that clients often ask for:

- Multi-format document ingestion.
- Deterministic quality checks alongside AI generation.
- Human-reviewable diffs rather than opaque rewrites.
- Exportable client deliverables.
- Privacy-aware configuration and secret handling.
- Testable Python modules behind a simple Streamlit product surface.

## Documentation

| Document | What it holds |
| --- | --- |
| `docs/MANUAL_ACTIONS_REQUIRED.md` | What only the owner can do, in order |
| `docs/COMMERCIAL_LAUNCH_CHECKLIST.md` | The state of every launch item |
| `docs/DEPLOYMENT_GUIDE.md` | Hosting, settings, the webhook service, backups, smoke test |
| `docs/TEST_REPORT.md`, `docs/QA_TEST_PLAN.md` | Test results and the test plan |
| `docs/ACCEPTANCE_REVIEW.md` | The independent review and the status of each issue |
| `docs/SECURITY_REVIEW.md` | Security findings and their status |
| `docs/IMPLEMENTATION_REPORT.md`, `docs/EXECUTION_PROGRESS.md` | What was built, and the record of the run |
| `docs/UNIT_ECONOMICS.md`, `docs/UPDATED_ROADMAP.md` | Costs and pricing; what to do next |

## Citation

If this repository is useful in research, review, or portfolio evaluation, cite the metadata in
`CITATION.cff`.

## Author

**Dr. Muhammad Shoaib**<br>
GitHub: [@drmshoaib](https://github.com/drmshoaib)
