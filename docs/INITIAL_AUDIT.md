# Initial audit

Recorded on 11 December 2026, before the launch-readiness work, at commit `8d99a82` on `main`.

## Repository state

- Branch `main`, level with `origin/main`. The only untracked paths are `AGENTS.md` (owner's file) and `.claude/` (local tool settings); both stay out of every commit.
- History: 12 commits, from the initial MVP polish to the roadmap (`docs/ROADMAP.md`).
- Size: 6,574 lines of Python outside `archive/`, with `app.py` at 1,634 lines.
- Runtime: Streamlit 1.57 on Python 3.12, deployed on Streamlit Community Cloud. Local checks use system Python (`/opt/anaconda3`); the project `venv/` lacks Streamlit and pytest.

## Baseline tests

Command: `SCHOLARFIX_DB_PATH=<scratch>/base.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -rs`

Result: **113 passed, 12 skipped** in 4.9 s. The 12 skips are the PostgreSQL variants of the ledger tests, which need `TEST_DATABASE_URL`.

Lint (`ruff check .`): 7 errors, all old and outside the product code. They are six E402 in `scripts/benchmark.py` and one I001 in `tests/test_parsers_optional.py`.

## Local environment limits

| Item | State |
| --- | --- |
| PostgreSQL server | Not installed (no `postgres`, `psql`, `pg_ctl`, Docker or Postgres.app) |
| `stripe`, `Authlib`, `psycopg` | Listed in requirements, not installed in system Python |
| `sentry_sdk` | Not installed |
| OpenAI | A key exists in `.env`, but the account has no credit (HTTP 429 `insufficient_quota`); no live calls will be made |
| Stripe | No keys; test mode not available locally |

## What exists

- **Parsing:** PDF (PyMuPDF plain text, page by page), DOCX (python-docx), LaTeX (pylatexenc), BibTeX matching.
- **Checks:** citations against the reference list, Crossref verification, journal requirement profiles, clarity (long sentences, repeated words, undefined acronyms), and a notation hint.
- **Report:** findings ordered by severity, exported as PDF and Markdown.
- **Rewriting:** passage planning, OpenAI rewrite, paragraph-by-paragraph accept or reject, Word export with tracked changes, clean PDF and diff.
- **Accounts:** `st.login` (OIDC), a SQLite or PostgreSQL ledger with an advisory lock per account, and a free trial allowance.
- **Billing:** Stripe Checkout through a gateway wrapper. Credit is applied by polling the Checkout Session from the server, and is idempotent on `stripe:<session id>`.
- **Pages:** the landing page, How it works, Pricing, Questions, About, and draft privacy and terms with placeholders.

## Issues found

Critical or high, blocking a paid launch:

1. **No webhook or reconciliation.** A paid Checkout is credited only when the customer returns and their session settles it. If they never return, they have paid and hold no credit until their next sign-in.
2. **No database migrations.** The schema is created ad hoc with `CREATE TABLE IF NOT EXISTS`. There is no versioning, no purchase records table separate from the ledger, and no usage accounting.
3. **No startup validation of production settings.** A deployment with half its configuration fails late and unclearly.
4. **OpenAI calls have no timeout, retry or rate-limit handling.** The model is fixed by one environment variable, and there is no token or cost accounting.
5. **No rewrite validation.** Nothing checks that citations, numbers or mathematics survive a rewrite. Text inside the manuscript is passed to the model with no guard against prompt injection.
6. **PDF extraction** uses plain page text. Two-column papers can interleave columns, and no confidence measure warns the user.
7. **The manuscript is lost on sign-in.** Streamlit's OIDC callback redirects to the base URL and starts a new session.
8. **No account deletion.**
9. **Legal pages are drafts with placeholders.** No review of OpenAI or Crossref retention has been recorded.
10. **No product analytics, feedback on findings or admin view.** The demand questions in the roadmap cannot be answered.

Medium:

- No error monitoring and no structured logging policy for manuscript text.
- Dependencies are unpinned, so installs are not reproducible. `requirements_clean.txt` duplicates `requirements.txt`.
- Upload validation is by extension and Streamlit's 25 MB limit. There are no page-count or text-size limits before processing.
- Word output has unit tests but has never been opened in Word.
- `app.py` holds UI, flow and account logic in one module. This is acceptable for now; a full split is out of scope.

## Backlog in priority order

1. Database migrations, purchase and usage tables, and database initialisation.
2. A Stripe webhook endpoint with signature verification, plus reconciliation, sharing one idempotent credit path.
3. Configuration validation, a complete configuration template and optional error monitoring.
4. OpenAI hardening: timeouts, retries, cost accounting, and the rewrite validator and injection guard.
5. PDF extraction quality and a confidence notice; false-positive review of the checks.
6. Keeping the manuscript across sign-in (temporary, single use, in memory) and account deletion.
7. Analytics, feedback on findings and an admin dashboard.
8. Legal pages based on actual behaviour, and a security review.
9. Selected integrity checks: figure, table and equation references, numbering, DOIs, reference formatting, retractions.
10. The documentation set: deployment, manual actions, launch checklist, unit economics, updated roadmap.

## External services needing owner action

Google OAuth client (sign-in), PostgreSQL host, Stripe account (products, prices, webhook endpoint and signing secret), OpenAI billing, an optional Sentry project, and a host for the webhook endpoint if Streamlit Cloud is kept for the app.
