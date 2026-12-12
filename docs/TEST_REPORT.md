# Test report

12 December 2026. Branch `launch/phase1`, at commit `ea72793` (the merge of the acceptance-review fixes).

## Result

| | Baseline (`8d99a82`, 11 December) | Before the acceptance fixes (`4c21a8c`) | Now (`ea72793`) |
| --- | --- | --- | --- |
| Passed | 113 | 855 | 941 |
| Skipped | 12 | 26 | 63 |
| Failed | 0 | 0 | 0 |
| xfailed | 0 | 0 | 0 |
| Tests collected | 125 | 881 | 1,004 |
| Time | 4.9 s | 56.4 s | 61.0 s |
| Test files | 11 | 40 | 42 |

Command, the same for all three runs apart from `-q -rs`:

```
SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q -rs
```

Final line of the run: `941 passed, 63 skipped in 61.02s`.

The skips rose from 26 to 63 because the webhook and reconciliation tests now run on both backends, and the PostgreSQL variants skip on a machine with no server. The suite has 37 more cases that need PostgreSQL than at `4c21a8c`; with a server they run (see "Continuous integration" below).

Lint: the command CI runs passes (`ruff check` over every tracked Python file outside `archive/`, and over `scripts/benchmark.py` with E402 ignored). Plain `ruff check . --exclude .claude,venv,archive` still reports the six E402 errors in `scripts/benchmark.py`, which set `sys.path` before their imports and were present at the baseline. Run without the exclusions, ruff also scans the `.claude/worktrees` copies and reports more.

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
| After the final integration (`4c21a8c`) | 855 | 26 | 0 | 0 |
| After the acceptance fixes (`ea72793`) | 941 | 63 | 0 | 0 |

No test was deleted or skipped to reach the final figure. Two tests were rewritten in the acceptance fixes so that they fail when the money path fails (ACC-9); they keep their names. The strict xfail tests written by the security and QA review (37 at their peak) each named a finding; as each finding was fixed the marker was removed, and the tests now pass. Twelve existing test expectations changed, each for a stated reason (`docs/work/F-security-fixes.md`, `docs/work/G-final-integration.md`).

## Test environment

| Item | State |
| --- | --- |
| Machine | macOS (Darwin 24.6.0), development Mac |
| Python | 3.12.2, system interpreter (`python3`); the project `venv/` lacks Streamlit and pytest |
| Streamlit | 1.57.0 |
| OpenAI SDK | 1.88.0 |
| Installed and used | PyMuPDF, pylatexenc, python-docx, reportlab, Starlette, httpx, python-dotenv |
| Not installed | `psycopg`, `stripe`, `Authlib`, `sentry_sdk`, `pip-audit` |
| PostgreSQL server | None locally (no `postgres`, `psql`, Docker or Postgres.app). GitHub Actions supplies PostgreSQL 16; see "Continuous integration" |
| LibreOffice | Not installed |
| Microsoft Word | Present on the machine; not used |
| Secrets | No provider key was read or used by the suite |

Because `psycopg`, `stripe`, `Authlib` and `sentry_sdk` are absent, the suite exercises the code that wraps them through fakes injected at the boundary, and tests that import them directly are written to skip or to fake the module.

## Test files by area

Counts are tests collected, so a test that runs on two backends counts twice.

**Platform: 284**

| File | Tests | Covers |
| --- | --- | --- |
| `test_migrations_and_store.py` | 25 | Migration order and re-runs, legacy databases, CHECK constraints, no negative balances, concurrent crediting from many SQLite connections, unreachable PostgreSQL reported without the URL |
| `test_postgres_dialect.py` | 5 | The PostgreSQL statements and every table named in the test clean-up list; run without a server |
| `test_webhook_and_reconcile.py` | 95 | Signature checks, stale and future timestamps, duplicate and out-of-order events, unpaid and failed sessions, unknown plans, refunds, refunds before the credit, deleted accounts, the three-path race, the production start-up refusal, the Starlette routes, reconciliation dry run and `--apply`; the store tests run on SQLite and PostgreSQL (34 PostgreSQL variants skip) |
| `test_accounts_and_billing.py` | 63 | Ledger, trial, Checkout settlement, balance, reserve and release, refunds; each store test runs on SQLite and on PostgreSQL (28 PostgreSQL variants skip) |
| `test_config_and_hygiene.py` | 58 | `validate()` for each setting, templates, `.gitignore`, dependency pins, dev-mode rules |
| `test_analytics_and_admin.py` | 16 | Event filtering, pseudonyms, admin figures with refunds and net revenue by currency, Sentry scrubbing and its fallback |
| `test_handover_and_app_platform.py` | 22 | Hand-over expiry and caps, restore after sign-in, admin page access, account deletion, database outage, production stop |

**Manuscripts: 231**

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
| `test_uncited_author_year.py` | 16 |

These use the invented fixtures in `tests/fixtures/` and the documents built in `tests/synthetic_docs.py` (a two-column PDF, an image-only PDF, a Word file with equations, footnotes, tables and tracked deletions, and a 60-page manuscript). Each fixture has known problems and distractors, and the tests assert that exactly the known problems are reported.

**Rewriting: 163**

| File | Tests | Covers |
| --- | --- | --- |
| `test_rewrite_validation.py` | 85 | Prompt structure, random markers, preservation rules, spelling detection, each output check accepting faithful rewrites and rejecting changed ones, including changed signs, comparisons and order of numbers |
| `test_rewrite_recovery.py` | 41 | Retry, double rejection, injected instruction, outage, timeout, quota, error classification, malformed responses, usage totals; six tests run the real OpenAI SDK over `httpx.MockTransport` |
| `test_rewrite_exports.py` | 11 | Unzips the Word file and parses every part; accept-all and reject-all; special characters; A4 page |
| `test_rewrite_charging.py` | 9 | `app.run_rewrite` with a stand-in for Streamlit and a real SQLite ledger, including no charge for unchanged passages and the hourly cap on uncharged requests |
| `test_rewrite_and_docx.py` | 10 | Rewrite planning and the tracked-changes file |
| `test_sections_and_rewrite.py` | 7 | Section splitting and rewrite errors |

**User experience: 70**

| File | Tests |
| --- | --- |
| `test_user_journey.py` | 31 |
| `test_accessibility_css.py` | 5 |
| `test_landing_page.py` | 6 |
| `test_legal_pages.py` | 28 |

**Security and QA: 212**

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
| `test_qa_flows.py` | 8 |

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
- PostgreSQL: a fake `psycopg` module for the unreachable-server tests. No query ran on PostgreSQL on the development Mac. The PostgreSQL variants are written, and GitHub Actions is meant to run them; that run has not yet happened (see "Continuous integration").
- Sentry: scrubbing is tested on event dictionaries; `sentry_sdk` is not installed.

**Not tested at all in the suite**

- Any call to real PostgreSQL, Stripe, OpenAI, Google or Crossref, from the development Mac. The only live traffic of any kind was during development, outside the suite: four Crossref lookups (three well-known retracted papers by DOI and one title search) with a generic User-Agent and no manuscript text, to confirm the field names.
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

63 skipped, in two groups.

| Count | Where | Reason | How to run |
| --- | --- | --- | --- |
| 28 | `tests/test_accounts_and_billing.py` | `TEST_DATABASE_URL not set`. The PostgreSQL variants of the ledger, checkout, trial, reserve and refund tests. The fixture `store_factory` runs each test on SQLite and on PostgreSQL | Set `TEST_DATABASE_URL` to a throwaway PostgreSQL database; `psycopg` must be installed. The command is in `docs/MANUAL_ACTIONS_REQUIRED.md`, section 11 |
| 34 | `tests/test_webhook_and_reconcile.py` | `TEST_DATABASE_URL not set`. The PostgreSQL variants of the webhook, reconciliation, refund-before-credit and three-path race tests | As above |
| 1 | `tests/test_rewrite_exports.py` | `LibreOffice is not installed`. The test converts the tracked-changes file with `soffice --headless` to check that a real word processor can read it | Install LibreOffice and re-run the file |

That is 62 PostgreSQL cases and one LibreOffice case. The baseline had 12 skips, the PostgreSQL variants of the tests that existed then.

## Continuous integration

`.github/workflows/tests.yml`, a workflow named `tests`, runs on every push, every pull request and on request. It uses Ubuntu 24.04, Python 3.12 and a `postgres:16` service container, installs the system packages in `packages.txt` and the Python requirements of the app and the webhook service, and sets `TEST_DATABASE_URL` for a throwaway database. It needs no secrets and calls no outside service.

It adds three things the laptop run cannot:

- The 62 PostgreSQL cases run. The Tests step fails if the log still contains "TEST_DATABASE_URL not set", so a skipped PostgreSQL case cannot pass unnoticed. The one skip expected there is the LibreOffice round trip, unless the runner has LibreOffice.
- A `psycopg` connection check before the tests, so a database that did not start is reported as such.
- The `ruff` check, run even when the tests fail.

The workflow has not run. Nothing has been pushed, so the PostgreSQL code (the advisory locks, the `?` to `%s` rewriting, the migrations and the row counts after `ON CONFLICT DO NOTHING`) has still not run on a server. The first run is the first evidence. It tests PostgreSQL 16; if the production database is newer, change `image: postgres:16` to match.

One defect came out of the review that led to this workflow. The PostgreSQL path relied on READ COMMITTED isolation for its per-account advisory lock without stating it, so a server or role default of REPEATABLE READ would let a charge miss the one before it. Every transaction now begins with `BEGIN ISOLATION LEVEL READ COMMITTED`. SQLite cannot show this fault, because `BEGIN IMMEDIATE` locks the whole file.

## Acceptance review

An independent reviewer, who wrote none of the code, examined the branch at `4c21a8c` and reported on 12 December in `docs/ACCEPTANCE_REVIEW.md`. The reviewer ran the suite, drove the app through Streamlit's `AppTest` on three synthetic manuscripts and in a browser at 1280 px and 375 px, probed the payment code with scratch scripts, and had the money-path tests mutated to see whether they would notice a broken implementation. No call went to OpenAI, Stripe or Crossref.

**Verdict.** Ready for a free beta, used signed out. Not ready to take money. The free report was reliable on the three manuscripts and the payment core credited exactly once in every SQLite race tried.

**Issues.** Sixteen, none critical: three high (ACC-1 to ACC-3), six medium (ACC-4 to ACC-9) and seven low (ACC-10 to ACC-16). Fourteen are fixed and two are partly fixed.

| ID | Severity | Issue | Status |
| --- | --- | --- | --- |
| ACC-1 | High | Rewrite validation accepted a dropped minus sign and reordered numbers | Partly fixed (`4a7a8c6`): signs, comparisons, same-unit order and repeats are checked; numbers of different units can still move past each other |
| ACC-2 | High | Legal pages hold `[OWNER: ...]` and production did not refuse them | Fixed (`c80aaa4`); the owner still fills the pages |
| ACC-3 | High | PostgreSQL ledger never executed | Partly fixed (`95724ad`): CI workflow and an isolation-level fix; no server run yet |
| ACC-4 | Medium | A refund before the credit was lost, and the payment credited later | Fixed (`e9604e8`, migration 5) |
| ACC-5 | Medium | Webhook service ran on local SQLite in production without `DATABASE_URL` | Fixed (`0069f95`) |
| ACC-6 | Medium | No uncited-reference check for author-year manuscripts | Fixed (`b974bfc`) |
| ACC-7 | Medium | Failed or rejected rewrites were free and unlimited | Fixed (`33e911c`): hourly cap |
| ACC-8 | Medium | Reconciliation misreported purchases of deleted accounts | Fixed (`1121172`) |
| ACC-9 | Medium | Money-path tests weaker than their names | Fixed (`93c2b8b`, `95724ad`) |
| ACC-10 | Low | "Payment received" shown when nothing was verified | Fixed (`cfcc2df`) |
| ACC-11 | Low | "New document" left the previous findings in session memory | Fixed (`cfcc2df`) |
| ACC-12 | Low | On a phone, "New document" covered the ScholarFix name | Fixed (`bc25fdd`) |
| ACC-13 | Low | Passages returned unchanged were charged | Fixed (`899e65b`) |
| ACC-14 | Low | The Sentry fallback dropped `include_local_variables=False` | Fixed (`f849bf3`) |
| ACC-15 | Low | Admin revenue ignored refunds and assumed two-decimal currencies | Fixed (`0f96549`) |
| ACC-16 | Low | Awkward over-limit wording without a word count | Fixed (`256f3aa`) |

**Still needs a real service.** Nothing in the suite replaces these:

- A green GitHub Actions run with the PostgreSQL cases executed (ACC-3).
- A Stripe test-mode purchase end to end: Checkout, the webhook, a closed-tab purchase, a refund and a refund before credit.
- Real Google sign-in and the hand-over across its redirect.
- The OpenAI quality check: rewrite rejection rate, real cost per 1,000 words and live quota behaviour.
- The tracked-changes file opened in Microsoft Word.
- Real journal PDFs, a screen reader and `pip-audit`.
