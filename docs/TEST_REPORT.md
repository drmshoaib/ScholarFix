# Test report

12 December 2026. Branch `launch/phase1`, at commit `4c21a8c`.

## Result

| | Baseline (`8d99a82`, 11 December) | Now (`4c21a8c`, 12 December) |
| --- | --- | --- |
| Passed | 113 | 855 |
| Skipped | 12 | 26 |
| Failed | 0 | 0 |
| xfailed | 0 | 0 |
| Tests collected | 125 | 881 |
| Time | 4.9 s | 56.4 s |
| Test files | 11 | 40 |

Command, the same for both runs apart from `-q -rs`:

```
SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q -rs
```

Final line of the run: `855 passed, 26 skipped in 56.37s`.

Lint: `ruff check . --exclude .claude,venv,archive` reports six E402 errors, all in `scripts/benchmark.py` and all present at the baseline. (The baseline had a seventh, an I001 in `tests/test_parsers_optional.py`, which the manuscripts workstream fixed.) Run without the exclusions, ruff also scans the `.claude/worktrees` copies and reports more.

How the count moved. These figures come from the workstream notes; each ran on its own branch, so they do not add up to the final figure.

| Point | Passed | Skipped | xfailed | Failed |
| --- | --- | --- | --- | --- |
| Baseline | 113 | 12 | 0 | 0 |
| Experience workstream | 147 | 12 | 0 | 0 |
| Rewriting workstream | 225 | 13 | 0 | 0 |
| Platform workstream | 253 | 18 | 0 | 0 |
| Manuscripts workstream | 270 | 12 | 0 | 0 |
| Security review branch | 237 | 13 | 37 | 0 |
| After merging all workstreams | 515 | 20 | 31 | 36 |
| After the first fix pass | 615 | 27 | 18 | 0 |
| After the second fix pass (before the last two commits) | 770 | 26 | 16 | 5 |
| Final | 855 | 26 | 0 | 0 |

No test was deleted or skipped to reach the final figure. The strict xfail tests written by the security and QA review (37 at their peak) each named a finding; as each finding was fixed the marker was removed, and the tests now pass. Twelve existing test expectations changed, each for a stated reason (`docs/work/F-security-fixes.md`, `docs/work/G-final-integration.md`).

## Test environment

| Item | State |
| --- | --- |
| Machine | macOS (Darwin 24.6.0), development Mac |
| Python | 3.12.2, system interpreter (`python3`); the project `venv/` lacks Streamlit and pytest |
| Streamlit | 1.57.0 |
| OpenAI SDK | 1.88.0 |
| Installed and used | PyMuPDF, pylatexenc, python-docx, reportlab, Starlette, httpx, python-dotenv |
| Not installed | `psycopg`, `stripe`, `Authlib`, `sentry_sdk`, `pip-audit` |
| PostgreSQL server | None (no `postgres`, `psql`, Docker or Postgres.app) |
| LibreOffice | Not installed |
| Microsoft Word | Present on the machine; not used |
| Secrets | No provider key was read or used by the suite |

Because `psycopg`, `stripe`, `Authlib` and `sentry_sdk` are absent, the suite exercises the code that wraps them through fakes injected at the boundary, and tests that import them directly are written to skip or to fake the module.

## Test files by area

Counts are tests collected, so a test that runs on two backends counts twice.

**Platform: 220**

| File | Tests | Covers |
| --- | --- | --- |
| `test_migrations_and_store.py` | 25 | Migration order and re-runs, legacy databases, CHECK constraints, no negative balances, concurrent crediting from many SQLite connections, unreachable PostgreSQL reported without the URL |
| `test_webhook_and_reconcile.py` | 45 | Signature checks, stale and future timestamps, duplicate and out-of-order events, unpaid and failed sessions, unknown plans, refunds, the Starlette routes, reconciliation dry run and `--apply` |
| `test_accounts_and_billing.py` | 58 | Ledger, trial, Checkout settlement, balance, reserve and release; each store test runs on SQLite and on PostgreSQL (25 PostgreSQL variants skip) |
| `test_config_and_hygiene.py` | 58 | `validate()` for each setting, templates, `.gitignore`, dependency pins, dev-mode rules |
| `test_analytics_and_admin.py` | 12 | Event filtering, pseudonyms, admin figures, Sentry scrubbing |
| `test_handover_and_app_platform.py` | 22 | Hand-over expiry and caps, restore after sign-in, admin page access, account deletion, database outage, production stop |

**Manuscripts: 215**

| File | Tests |
| --- | --- |
| `test_extraction.py` | 26 |
| `test_citation_styles.py` | 41 |
| `test_citations_and_bibtex.py` | 15 |
| `test_integrity_checks.py` | 36 |
| `test_findings_quality.py` | 19 |
| `test_retractions.py` | 11 |
| `test_edge_cases.py` | 19 |
| `test_reference_and_journal_checks.py` | 22 |
| `test_parsers_optional.py` | 5 |
| `test_text_metrics.py` | 6 |
| `test_feedback_and_reports.py` | 12 |
| `test_report_verdict.py` | 3 |

These use the invented fixtures in `tests/fixtures/` and the documents built in `tests/synthetic_docs.py` (a two-column PDF, an image-only PDF, a Word file with equations, footnotes, tables and tracked deletions, and a 60-page manuscript). Each fixture has known problems and distractors, and the tests assert that exactly the known problems are reported.

**Rewriting: 130**

| File | Tests | Covers |
| --- | --- | --- |
| `test_rewrite_validation.py` | 58 | Prompt structure, random markers, preservation rules, spelling detection, each output check accepting faithful rewrites and rejecting changed ones |
| `test_rewrite_recovery.py` | 40 | Retry, double rejection, injected instruction, outage, timeout, quota, error classification, malformed responses, usage totals; six tests run the real OpenAI SDK over `httpx.MockTransport` |
| `test_rewrite_exports.py` | 11 | Unzips the Word file and parses every part; accept-all and reject-all; special characters; A4 page |
| `test_rewrite_charging.py` | 4 | `app.run_rewrite` with a stand-in for Streamlit and a real SQLite ledger |
| `test_rewrite_and_docx.py` | 10 | Rewrite planning and the tracked-changes file |
| `test_sections_and_rewrite.py` | 7 | Section splitting and rewrite errors |

**User experience: 63**

| File | Tests |
| --- | --- |
| `test_user_journey.py` | 30 |
| `test_accessibility_css.py` | 4 |
| `test_landing_page.py` | 6 |
| `test_legal_pages.py` | 23 |

**Security and QA: 209**

| File | Tests |
| --- | --- |
| `test_security_auth_billing.py` | 31 |
| `test_security_config.py` | 7 |
| `test_security_logging.py` | 7 |
| `test_security_redos.py` | 25 |
| `test_security_rendering.py` | 24 |
| `test_security_store.py` | 16 |
| `test_security_third_parties.py` | 29 |
| `test_security_uploads.py` | 16 |
| `test_qa_documents.py` | 49 |
| `test_qa_flows.py` | 5 |

**Integration: 44.** `test_integration_wiring.py` (22) checks that the platform work is wired into `app.py`: analytics events and finding feedback, ledger reasons, usage on failure, database outages on each page, and the sign-in hand-over. `test_final_integration.py` (22) covers the Crossref run limit, the upload-size messages, Latin-1 .bib files, equation markers through rewriting and export, and the extraction notice and confidence labels.

## What is tested with fakes, and what is tested for real

**Real, inside the suite**

- The SQLite ledger and every store method, including concurrent crediting from many connections.
- The Starlette webhook routes, called through Starlette's test client, with our own signature code.
- The Streamlit app, run through Streamlit's `AppTest` (landing, sample paper, report, improve, export, pricing, admin, account deletion, outage and production-stop pages).
- File parsing with the real libraries: PyMuPDF, python-docx, pylatexenc and reportlab. The Word and PDF files are built and read back; the tracked-changes file is unzipped and each XML part parsed.
- The OpenAI SDK 1.88.0 itself, over `httpx.MockTransport`: rate limits retried, quota not retried, server errors retried, timeouts retried and given up, configured timeout and retry count applied.
- The deterministic checks, on synthetic documents, and their running time on hostile input (twelve hostile cases, a realistic 1 MB control and a growth test).

**Fakes**

- Stripe: `FakeGateway` and scripted Checkout Session states. The `stripe` package is not installed.
- OpenAI: a fake client that returns scripted rewrites, failures and malformed responses, apart from the six SDK-level tests above.
- Crossref: a stand-in that returns scripted records, including retractions.
- Google sign-in: identity claims are supplied directly to `email_from_identity`; no OAuth flow runs.
- PostgreSQL: a fake `psycopg` module for the unreachable-server tests. No query ran on PostgreSQL.
- Sentry: scrubbing is tested on event dictionaries; `sentry_sdk` is not installed.

**Not tested at all in the suite**

- Any call to real PostgreSQL, Stripe, OpenAI, Google or Crossref. The only live traffic of any kind was during development, outside the suite: four Crossref lookups (three well-known retracted papers by DOI and one title search) with a generic User-Agent and no manuscript text, to confirm the field names.
- Microsoft Word. The tracked-changes file has not been opened in Word, or in LibreOffice, which is not installed.
- Real browsers other than the development checks listed below.
- Screen readers.

**Checked by hand during development, outside the suite**

These were run once, in throwaway virtual environments or on a local port, and are not repeatable by `pytest`.

- `billing/stripe_gateway.py` against stripe 17.1.0 talking to a local stub server; signatures made by our code accepted by `stripe.Webhook.construct_event`, and the reverse.
- psycopg 3.3.10: a refused connection became `DatabaseUnavailable` at once, with no password in the message.
- `webhook_app.py` under uvicorn with SQLite: first delivery credited, repeat reported as duplicate, wrong secret and stale timestamp refused, log free of email addresses.
- The sign-in hand-over in a real browser, with Authlib 1.9.11 and a stub identity provider: the cookie was set before the redirect, the sample paper was open on return, and the cookie was gone.
- The app in a browser at desktop width and at 375 px, including keyboard focus on the example cards and an unreadable upload.

## Skipped tests

26 skipped, in two groups.

| Count | Where | Reason | How to run |
| --- | --- | --- | --- |
| 25 | `tests/test_accounts_and_billing.py`, lines 89, 97, 107, 122, 140, 165, 173, 185, 193, 217, 285, 299, 311, 327, 342, 427, 434, 443, 453, 475, 490, 507, 518, 534, 550 | `TEST_DATABASE_URL not set`. These are the PostgreSQL variants of the ledger, checkout, trial, reserve and refund tests. The fixture `store_factory` runs each test on SQLite and on PostgreSQL | Set `TEST_DATABASE_URL` to a throwaway PostgreSQL database; `psycopg` must be installed. The command is in `docs/MANUAL_ACTIONS_REQUIRED.md` |
| 1 | `tests/test_rewrite_exports.py`, line 203 | `LibreOffice is not installed`. The test converts the tracked-changes file with `soffice --headless` to check that a real word processor can read it | Install LibreOffice and re-run the file |

The baseline had 12 skips, the PostgreSQL variants of the tests that existed then. The other 13 are PostgreSQL variants of tests added since, plus the LibreOffice check.

## Acceptance review

See docs/ACCEPTANCE_REVIEW.md.
