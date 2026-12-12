# Implementation report

12 December 2026. Branch `launch/phase1`, from `8d99a82` on `main`: 48 commits, 109 files changed, about 21,600 lines added and 800 removed. Nothing has been pushed or merged.

This report records what the launch-readiness work built, why it was built that way, and what behaves differently from before. The starting point is `docs/INITIAL_AUDIT.md`; the sources are the workstream notes in `docs/work/`, `docs/SECURITY_REVIEW.md`, `docs/QA_TEST_PLAN.md` and the code. Test results are in `docs/TEST_REPORT.md`, and the owner's remaining tasks are in `docs/MANUAL_ACTIONS_REQUIRED.md`.

## Summary

The audit found ten blocking issues for a paid launch. All ten now have a code answer. Four of them depend on an owner action before they can be called finished, because the code has never run against the real service: PostgreSQL, Stripe, Google sign-in and OpenAI. The suite grew from 113 passed and 12 skipped to 855 passed and 26 skipped. The 26 skips are 25 PostgreSQL variants and one LibreOffice check.

| Audit issue | Answer in code | Still needs |
| --- | --- | --- |
| 1. No webhook or reconciliation | `webhook_app.py`, `billing/webhook.py`, `scripts/reconcile_payments.py`, one shared credit path | Deploying the webhook host and a Stripe test purchase |
| 2. No migrations | `accounts/migrations.py` (four versions), `scripts/init_db.py` | A run against real PostgreSQL |
| 3. No start-up validation | `config.validate()`, production stop | None |
| 4. OpenAI without limits | Timeout, retries, quota handling, cost accounting | A funded OpenAI account |
| 5. No rewrite validation or injection guard | `check_rewrite`, system and user message split, random markers | Measuring rejection rates on real rewrites |
| 6. PDF extraction | Column-aware reader, quality rating, softened findings | Testing on real journal PDFs |
| 7. Manuscript lost on sign-in | In-memory, single-use hand-over | A check on Streamlit Community Cloud |
| 8. No account deletion | Account menu, with purchase records pseudonymised | None |
| 9. Legal pages were drafts | Rewritten from the app's behaviour; `[OWNER: ...]` placeholders remain | Owner details and a legal review |
| 10. No analytics, feedback or admin | `analytics/`, finding feedback, `?page=admin` | Real users |

## Architectural decisions

**Streamlit kept.** The product is not yet proven with customers, and a rewrite of the front end would add cost before there is evidence of demand. The known limits (no webhooks, a new session after sign-in, no custom domain on Community Cloud) are handled individually below. A move to a standard web front end is phase 4 in `docs/UPDATED_ROADMAP.md`.

**A separate webhook app.** A Streamlit script cannot receive an incoming HTTP request, so Stripe cannot notify it. `webhook_app.py` is a small Starlette app with `POST /stripe/webhook` and `GET /health`. It installs from `requirements-webhook.txt` only (Starlette, Uvicorn, python-dotenv, psycopg), needs no Stripe API key, and shares the PostgreSQL database with the app. Signatures are checked in `billing/webhook.py` with the standard library: HMAC SHA-256, constant-time comparison over every `v1` value, and a 300-second tolerance in both directions. In development the signatures were checked against the Stripe SDK (17.1.0) in both directions, outside the suite.

**One idempotent credit path.** `AccountStore.credit_purchase` writes the ledger row (reference `stripe:<session id>`, unique), marks the purchase credited and removes the pending checkout in one transaction. `billing.service.apply_checkout` decides what a Checkout Session means and calls it. The customer's return to the app, the "Refresh my balance" button, the webhook and `scripts/reconcile_payments.py` all go through `apply_checkout`, so a session is credited once whichever route arrives first. Purchase statuses move only forward (open, processing, failed or expired, credited), so a late "expired" event cannot undo a credit. The email credited is the one recorded when checkout started, never the one typed into Stripe.

**Migrations kept additive.** Each migration adds tables, columns or indexes and never drops or rewrites anything. The previous release therefore runs against a newer schema, and a rollback never needs a database change. Migrations are numbered, recorded in `schema_migrations`, and applied under a PostgreSQL advisory lock (`BEGIN IMMEDIATE` on SQLite), so two processes starting together do not collide.

**Analytics without cookies, with salted hashes.** `analytics.track` accepts 12 named events and an allow-list of property names; anything else is dropped. A signed-in user appears as an HMAC-SHA256 of the email keyed with `ANALYTICS_SALT` (cut to 32 hex characters); a visitor appears as a random id for that visit. No cookie is set, and no manuscript text, file name, section title or finding text is recorded. Calls run on a background thread and never raise. The reasoning and the retention position are in `analytics/PRIVACY.md`.

**No manuscript storage; an in-memory, single-use hand-over.** Streamlit's sign-in redirect starts a new session, which loses the open document. The `handover` module keeps the bytes in process memory under a random token for 15 minutes (30 MB per document, 200 MB in total), a first-party cookie carries the token, and the new session claims the document once and clears the cookie. Nothing is written to disk. The cost is that a restart or a second server process loses the document; the visitor then uploads again.

**Words reserved before the API call, then released.** `AccountStore.reserve` takes the words a request could use under the per-account lock before OpenAI is called, with the reference `reserve:<uuid>`. After validation, `release` returns the words of paragraphs that were not rewritten as one credit (`release:<uuid>`), applied once and never above the reservation. Charging after the call let two tabs spend the same balance (SEC-3). If the database is down at release time, the release waits in the session and is retried on the next page run. If the process dies between the two steps, a customer loses at most one request's reservation, capped by `REWRITE_MAX_WORDS_PER_REQUEST` (3,000).

**Deterministic checks preferred to LLM findings.** Every finding in the report comes from a rule that can be tested and explained: a citation with no reference, a label that is never defined, a DOI that cannot parse. An LLM finding cannot be tested for false positives in the same way, costs money on every upload, and sends manuscript text to a third party. The only OpenAI calls are the paid rewrites, and each rewrite is itself checked by rules (below).

## Platform

**Database.** Four migrations, in `accounts/migrations.py`:

| Version | Name | Adds |
| --- | --- | --- |
| 1 | ledger and pending checkouts | The schema the app already had, with `IF NOT EXISTS` |
| 2 | accounts, purchases, usage, events and finding feedback | Five tables, indexes and CHECK constraints (positive word counts, three-letter currency, closed set of statuses, "credited" if and only if `credited_at` is set) |
| 3 | trial grants | `trial_grants`, keyed by the salted email hash (SEC-11) |
| 4 | purchase payment intents and refunds | `payment_intent`, `refunded_amount`, `refunded_words`, `refunded_at` on `purchases` (SEC-16) |

`scripts/init_db.py` applies them; `--check` reports pending ones and exits 1 if there are any. The store opens a connection per operation, with `DATABASE_CONNECT_TIMEOUT` (default 5 s). Any connection error becomes `DatabaseUnavailable`, whose message carries no URL or password. After a failure the store refuses for 20 s rather than waiting out the timeout on every rerun. The app then carries on with free checks, says the account cannot be reached, and pauses buying and rewriting (QA-2, fixed).

**Payments.** Stripe Checkout through a gateway wrapper. Price IDs come from `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`, which override the placeholders in `assets/billing_plans.json`. The gateway refuses a `sk_live_` key outside production and a `sk_test_` key in production. A cancelled checkout settles its pending session. A returned session id is looked up only if it is one of the account's own pending checkouts (SEC-15).

**Webhook.** The endpoint handles `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired` and `charge.refunded`. Other event types get 200 without touching the database. It answers 400 for a bad or stale signature, 413 above 512 KiB, 503 when the database is down (so Stripe retries) and 500 when the endpoint has no signing secret. In production it ignores test-mode events. It logs session ids and outcomes, never email addresses.

**Reconciliation.** `scripts/reconcile_payments.py` lists the Checkout Sessions of the last `--days` days (default 7) from Stripe and credits any paid session that holds no credit. It reports only unless `--apply` is given, prints session ids and never email addresses, and exits 1 if any session needs attention.

**Refunds.** On `charge.refunded` the webhook matches the PaymentIntent to a credited purchase and removes the words the refund covers: the whole pack for a full refund, a proportional share rounded down for a partial one. Only the increase since the last recorded refund is applied, and the balance never goes below zero. Words already spent are not taken back. The ledger reads "Refund: N unused words removed". Disputes (`charge.dispute.created`) are not handled.

**Configuration.** `config.py` reads every setting from the environment. `config.validate()` lists missing or unsafe settings by name, never by value. With `APP_ENV=production` the app stops at start-up with that list when a critical setting is wrong: no PostgreSQL URL, development sign-in on, no `[auth]` block, a placeholder or short `cookie_secret` (under 32 characters), `ANALYTICS_SALT` under 16 characters, a non-https `APP_BASE_URL`, no `OPENAI_API_KEY`, or a Stripe key without a webhook secret or real Price IDs. Missing `CONTACT_EMAIL`, `ADMIN_EMAILS` or a Stripe key are logged as warnings. In development a banner shows the problems. `.env.example` and `.streamlit/secrets.toml.example` list every setting.

**Monitoring.** `analytics/monitoring.py` turns on Sentry only when `SENTRY_DSN` is set and `sentry-sdk` is installed (it is commented out in both requirements files). `before_send` removes exception messages, local variables, request data, headers, cookies, query strings, log arguments and user data. The webhook app has its own `/health` route, which returns 200 while the process runs and reports the database separately.

**Account deletion.** The account menu has a toggle, then typing DELETE, then a button. It removes the account, ledger, pending checkouts, usage rows, and the analytics events and feedback carrying the user's pseudonym. Purchase rows stay for tax records, with the email replaced by `deleted:<pseudonym>`. The trial record stays, so deleting and re-registering does not give a second trial.

**Hand-over.** See the decisions above. It works for the sample paper and for uploads, because `load_document` records the source for the hand-over when nobody is signed in.

**Analytics and admin.** Events recorded: `landing_view`, `upload`, `report_ok`, `extract_failed`, `rewrite_attempt`, `rewrite_ok`, `rewrite_failed`, `checkout_started`, `purchase_confirmed`, `sign_in`, `account_deleted` and `finding_feedback`. Rewrite usage (tokens and cost in micro-dollars) goes to the `usage` table. `?page=admin` is open only to the addresses in `ADMIN_EMAILS`; everyone else sees "This page does not exist". It shows the funnel (successful checks, upload to report, report to rewrite attempt, attempt to purchase), revenue, AI cost per 1,000 words, file types and feedback by category, for 7, 30 or 90 days or all time.

**Dependencies.** `requirements.txt` bounds each package from the tested version to below the next major release, and adds `stripe`, `Authlib` and `psycopg[binary]`. `pyproject.toml` matches it, with `monitoring` and `webhook` extras. `requirements_clean.txt`, a duplicate, was removed. `packages.txt` installs `fonts-dejavu-core` on Community Cloud. There is no lock file.

## Manuscripts

**Extraction quality.** The PDF reader works from PyMuPDF span data. It reads two-column pages column by column, keeps full-width blocks in place, removes running heads, footers and page numbers that repeat on at least 40% of pages, rejoins words hyphenated across lines, and keeps superscript numbers. The Word reader walks the document XML: tables, footnotes and endnotes, text boxes, content controls and superscripts are read, equations become `[equation]`, and deleted tracked text is skipped. The LaTeX reader strips comments and `\iffalse` blocks, expands simple macros (capped at `MAX_MACRO_EXPANSION_CHARS`), reports `\input` files that were not uploaded, and falls back to a regex conversion if `pylatexenc` fails. Text files are decoded by byte-order mark, then as UTF-8 with invalid bytes read as Windows-1252, so Latin-1 files keep their accents.

`parsers/quality.py` rates each extraction good, fair or poor with reasons: image-only pages, sparse text, uncertain column order, encoding damage, lost ligatures, letter-spaced text, missing LaTeX inputs. For fair or poor, high findings drop to medium with a note, a "Reading the file" finding explains the problem, and for a PDF it recommends the Word or LaTeX version. Upload limits (`config.py`) bound what a file may unpack to: 1,000 PDF pages, 2,000,000 characters, 100 MB unpacked for Word, 10 MB per PDF page, 5 MB of LaTeX source (SEC-2).

**Citation styles.** Numeric citations in brackets (`[1]`, `[1,3]`, `[1–5]`), superscript numbers when the list is numbered, and author-year forms: one, two and "et al." authors, year suffixes, "n.d.", narrative and parenthetical forms, particles (van, de, Ó, Mac) and non-ASCII names, compared after removing accents, here and against .bib entries. Intervals such as `[0, 1]` are not citations. Each finding carries a confidence (high, medium or low). An unclear form is reported at lower severity with the words "these may not be citations".

**Integrity checks.** Figures, tables and equations referred to without a caption; caption gaps and repeated numbers; figures never referred to; LaTeX references to undefined labels, labels defined twice and floats never referred to; malformed DOIs; duplicate references and duplicate .bib entries; inconsistent reference formatting (needs eight classified entries and an 80% majority); spelling consistency (-ise/-ize, British/American, "data set"/"dataset"); and undefined acronyms. Retracted references are found from the Crossref records the online reference check already fetches: a retraction is high, an expression of concern or partial retraction medium, and corrections are ignored. Journal checks no longer require a "Conclusion" heading, count words as a word processor does, and treat a count within 5% over a limit as medium.

Abstract-to-results numerical consistency was not built. Abstract numbers are routinely rounded, converted or derived, and no rule found separated real inconsistencies from these at a useful false-positive rate.

**Crossref etiquette.** Process-wide slots keep all sessions within Crossref's pool limits (one request at a time in the public pool, three with `CROSSREF_MAILTO`), requests are paced, a 429 or 503 holds back every request for the `Retry-After` time, and a session may start `REFERENCE_CHECKS_PER_HOUR` (5) verification runs an hour (SEC-5). Only reference text is sent, each entry cut to 600 characters, and never text that follows the list (SEC-21).

**Speed.** A synthetic 60-page, 31,660-word manuscript takes 0.57 s (PDF), 0.39 s (Word) and 1.16 s (LaTeX) from file to findings on the development Mac. Slow regular expressions were removed (SEC-1); the slowest check on 3 MB of hostile input takes 1.9 s.

## Rewriting

**Client limits.** The OpenAI client has a 60 s timeout (10 s to connect) and two retries (`OPENAI_TIMEOUT_SECONDS`, `OPENAI_MAX_RETRIES`). The SDK retries 408, 409, 429, 5xx, timeouts and dropped connections with backoff; a 429 for `insufficient_quota` is marked not to retry, because waiting does not help. Failures are sorted into `unavailable` (quota, 401, 403, 404), `service` (timeouts, 429, 5xx after retries) and `request`. A failure that would repeat stops the batch; finished passages are kept. The output budget is two thirds of the passage's characters plus 100 tokens, capped at 4,096 (SEC-6). Tokens and an estimated cost are recorded for every rewrite, priced from `config.py`.

**Injection guard.** The instructions are the system message. The passage is the user message, between markers carrying a random 8-character tag for each request, so manuscript text cannot close the passage early. The prompt says the passage is text to rewrite, never an instruction. This limits injection; it cannot rule it out.

**Validation.** `check_rewrite` compares each rewrite with its passage and rejects one that changes or adds citations, labels, references, mathematics, numbers with units, URLs, DOIs, LaTeX commands or comments, that falls outside half to one and a half times the original length (plus 10 words), or that contains remarks from the model. A rejected rewrite is requested once more with a reminder. If the second attempt fails, the paragraph keeps its original text and is not charged. Paragraphs of 6,000 characters or more are marked too long rather than cut. Spelling (British or American) is detected from the text and the prompt asks for it to be kept.

**Charging by reservation.** As above. A passage is charged `max(words, ceil(characters / 10))`, so text with few spaces pays for its length while ordinary prose is unaffected. Only validated rewrites are charged. Ledger reasons read "Rewrite (N words)" and "Rewrite: N unused words returned".

**Word export.** The tracked-changes file uses real `w:ins` and `w:del` markup with author "ScholarFix". Text is cleaned of XML-illegal characters (QA-1, fixed), the page is A4, and a Word paragraph made only of `[equation]` markers is kept, not rewritten. The export builds a new document, so equations are not copied; a note says so. The clean PDF registers a Unicode serif font (DejaVu Serif) when it finds one. **The file has not been opened in Microsoft Word.**

## User experience

The workstream walked the visitor's journey and fixed the friction found:

- Severity shown as a text label as well as colour; "Where: Introduction · 78 words" for each quote.
- "What we checked" always shown, listing each check and whether it ran. An "All clear" panel for an empty report.
- A progress status during extraction; separate, specific messages for unreadable, empty, scanned, too short (under 20 words), too long and over-25-MB files.
- "Useful" and "Not right" buttons on each finding, recorded without finding text.
- A visible balance check before a rewrite, a way on for signed-out visitors, "Check another manuscript" after download, and an example tracked-changes file for the sample.
- Plain messages when Crossref, rewriting or the account service is unavailable.
- Accessibility: text contrast of at least 4.5:1, focus rings on all controls, real headings, and a mobile layout with no horizontal scroll at 375 px. Nothing was tested with a screen reader.
- The extraction rating and each finding's confidence appear in the app when they are not "good" and "high".

## Security fixes

`docs/SECURITY_REVIEW.md` lists 21 findings. At the end of this work, 16 are fixed, SEC-11, SEC-16 and SEC-19 are partly fixed, SEC-18 is accepted and SEC-20 is open as an owner task.

| ID | Fix |
| --- | --- |
| SEC-1 | Linear scans for hostile input; 12 cases and a 1 MB growth test. No process-level timeout backstop |
| SEC-2 | Upload limits (see Manuscripts), each refusal explained to the visitor |
| SEC-3 | Words reserved under the account lock before the OpenAI call |
| SEC-4 | Development sign-in needs `REDPEN_DEV_MODE=true`, an `APP_ENV` other than production and a localhost `APP_BASE_URL` |
| SEC-5 | Crossref pacing and per-session run limit |
| SEC-6 | Charge follows length; output budget follows input |
| SEC-7, SEC-8 | `gatherUsageStats = false`; `showErrorDetails = "none"` in `.streamlit/config.toml` |
| SEC-9 | An email is accepted only when the identity token's `email_verified` is true |
| SEC-10 | Production refuses a placeholder or short `cookie_secret` |
| SEC-11 | One free trial per email, kept through deletion; no daily cap on new accounts |
| SEC-12, SEC-13, SEC-14 | Markdown escaping of file names and .bib keys; no file names in logs; no section titles in the ledger |
| SEC-15 | Only the account's own pending checkouts are looked up |
| SEC-16 | Delayed payments wait and are credited; refunds remove unspent words; disputes not handled |
| SEC-17 | System message, random-tag markers, validation, output cap |
| SEC-19 | Dependencies bounded; `pip-audit` not yet run |
| SEC-21 | Only reference text reaches Crossref |

## Significant fixes and changed behaviour

- **Price IDs** come from `STRIPE_PRICE_<PLAN ID>` environment variables, not from `assets/billing_plans.json`, whose values are placeholders. The pricing page reads prices from Stripe. If no pack has a real Price ID, the page says word packs are not on sale.
- **`REDPEN_DEV_MODE`** works only on localhost: it needs a localhost `APP_BASE_URL` and an `APP_ENV` other than production. Elsewhere it is ignored, with a warning in the log, and production start-up stops if it is set. `.env.example` sets it to `false`.
- **Stripe keys are checked against the environment.** A live key outside production, or a test key in production, is refused.
- **Production stops on unsafe configuration** (list above), where before a half-configured deployment failed late.
- **A rewrite is no longer free when the charge fails.** Words are held first, so that state cannot arise; a failed release is retried.
- **Word text** now has blank lines between paragraphs, `[equation]` placeholders, and footnote and table text. **LaTeX text** shows the abstract under an "Abstract" heading, moves the bibliography to the end, and prints no date when `\date` is absent.
- **Citation checks** need three distinct citations of each kind before reporting mixed styles (it was two), and an uncertain citation is reported at lower severity.
- **Journal checks** no longer require "Conclusion"; word counts include numbers; text after the references is excluded from the main-text count.
- **Findings from poor extractions are softened** and the file is reported as the problem.
- **Uploads over the limits are refused** with a message naming the limit.
- **A file that fails to read is not read again** on every rerun.
- **The `requirements_clean.txt` duplicate is gone**, and dependencies have upper bounds.
- **Twelve existing test expectations changed** (nine in the security fix pass, three in the final integration), each recorded with its reason in `docs/work/F-security-fixes.md` and `docs/work/G-final-integration.md`. None was deleted or weakened to hide a failure.

## Known limits

- The PostgreSQL code, migrations and advisory locks have run on SQLite only. 25 tests are written for PostgreSQL and skipped here.
- No real Stripe payment, Google sign-in or OpenAI rewrite has happened. The rewrite rejection and retry rates in `docs/UNIT_ECONOMICS.md` are assumptions.
- The hand-over lives in one process's memory.
- The store opens a connection per operation; over TLS to a hosted database that adds latency to each page view. A pool would help if it shows.
- The PDF and Word reports do not yet print the confidence label or the extraction notice.
- `events` and `finding_feedback` are never deleted automatically.
- No process-level timeout stands behind the regular-expression fixes (SEC-1), and PDF streams with filters other than FlateDecode are not measured before layout (SEC-2).
- The Crossref run limit is per session, so a visitor can reset it with a new session; the process-wide pacing still holds.
- Disputes are not handled, and a refund that matches no credited purchase is logged and left for manual adjustment.
- The README, `docs/QA_TEST_PLAN.md` (its results table dates from an earlier branch) and `docs/EXECUTION_PROGRESS.md` have not been brought up to date by this work; see `docs/TEST_REPORT.md` for current counts.
