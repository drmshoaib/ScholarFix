# Workstream A: platform

Branch `worktree-agent-a6357e8d3e63ccf36`. This note records what changed and why, how it was
tested, what still needs the owner, and the changes I need the lead to make in files I do not
own.

## What changed

**Database.** `accounts/migrations.py` adds numbered migrations recorded in
`schema_migrations`. Migration 1 is the schema the app already had (`ledger`,
`pending_checkouts`), written with `IF NOT EXISTS`, so existing databases adopt it without
change. Migration 2 adds `accounts`, `purchases`, `usage`, `events` and `finding_feedback`,
with indexes and CHECK constraints: positive word counts, three-letter currency, a closed set
of purchase statuses, and "credited" if and only if `credited_at` is set. Migrations run under
a PostgreSQL advisory lock (or `BEGIN IMMEDIATE` on SQLite) and only add objects, so the
previous release runs against a newer schema. `scripts/init_db.py` applies them, and
`--check` reports without changing anything (exit 1 if anything is pending).

`accounts/store.py` keeps the per-email advisory lock for charges and adds a PostgreSQL connect
timeout (`DATABASE_CONNECT_TIMEOUT`, default 5 s). Any connection or operational error becomes
`DatabaseUnavailable`, whose message carries no URL or password. After a failed connection
the store refuses for 20 s instead of waiting out the timeout on every rerun. The app catches it: free checks
carry on, the account menu says the account cannot be reached, and buying is paused.

**One crediting path.** `AccountStore.credit_purchase` inserts the ledger row (reference
`stripe:<session id>`, unique), marks the purchase credited and drops the pending checkout in
one transaction. `billing.service.apply_checkout` decides what a Checkout Session means
(paid, still processing, failed, expired, unknown plan, missing email) and calls it. The
customer's return to the app, "Refresh my balance", the webhook and
`scripts/reconcile_payments.py` all go through `apply_checkout`, so a session is credited at
most once however many routes reach it and in whatever order. Purchase statuses only move
forward (open, processing, failed or expired, credited), so a late "expired" or "unpaid"
event cannot undo a credit. The email credited is the one recorded when checkout started (or
`client_reference_id`), never the email the customer typed into Stripe.

**Webhook.** `billing/webhook.py` verifies `Stripe-Signature` with the standard library (HMAC
SHA-256, constant-time comparison over every `v1`, 300 s tolerance in both directions) and
handles `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
`checkout.session.async_payment_failed` and `checkout.session.expired`. Other event types get
200 without touching the database. `webhook_app.py` is a Starlette app with
`POST /stripe/webhook` and `GET /health`, a 512 KiB body limit, and production-only acceptance
of live-mode events. It needs only `requirements-webhook.txt`.

**Stripe configuration.** Price IDs come from `STRIPE_PRICE_<PLAN ID>` (for example
`STRIPE_PRICE_PACK_SMALL`), overriding the placeholders in `assets/billing_plans.json`. The
gateway refuses a `sk_live_` key outside production and a `sk_test_` key in production. A
cancelled checkout settles the pending session rather than leaving it.

**Configuration.** `config.APP_ENV` (`development` by default) and `config.validate()` list
missing or unsafe settings, never their values. In production the app stops with that list
if anything critical is wrong (no PostgreSQL URL, development sign-in on, no `[auth]`, short
`ANALYTICS_SALT`, non-https `APP_BASE_URL`, no OpenAI key, Stripe key without webhook secret
or Price IDs); in development it shows a banner. `REDPEN_DEV_MODE` is ignored when
`APP_ENV=production`. `.env.example` and `.streamlit/secrets.toml.example` list every setting.
I confirmed with Streamlit 1.57's own loader that top-level string and number secrets reach
`os.environ` and that TOML booleans and the `[auth]` table do not; the template says so.
`.gitignore` now also covers key files, OAuth client files, other `.streamlit/*.toml`,
SQLite side files and dumps.

**Sign-in and accounts.** `accounts/identity.py` takes the email only from the identity
token's `email` claim, normalises it, and refuses it when `email_verified` is false. A signed-in
user without a verified email sees a short explanation and a sign-out button. The account menu
has "Delete my account": a toggle, then typing DELETE, then a button. Deletion removes the
account, ledger, pending checkouts, usage, analytics events and feedback; purchase rows are
kept for tax records with the email replaced by `deleted:<pseudonym>`. The reasons are in
`analytics/PRIVACY.md`.

**Manuscript hand-over.** `handover/` keeps the open document in process memory for 15
minutes under a random token (single use, 30 MB per document, 200 MB in total). Before
`st.login` the app sets a first-party cookie with the token and waits 0.8 s for the browser to
store it; when the visitor comes back, `main()` reads `st.context.cookies`, clears the cookie,
claims the document once and calls `load_document`. It works today for the sample paper; for
uploads it needs request 1 below.

**Analytics and admin.** `analytics.track` records allow-listed events with a salted
pseudonym or a per-visit random id and filtered properties; it runs on a background thread and
never raises. `record_finding_feedback` and `record_usage` are ready for wiring. `sign_in`,
`checkout_started`, `purchase_confirmed` and `account_deleted` are wired. `?page=admin` shows
emails in `ADMIN_EMAILS` the funnel (successful checks, upload to report, report to rewrite
attempt, attempt to purchase), revenue, rewrite cost per thousand words, file types and
feedback by category, for the last 7, 30 or 90 days or all time; everyone else sees "This page does
not exist".

**Monitoring.** `analytics/monitoring.py` turns on Sentry only when `SENTRY_DSN` is set and
`sentry-sdk` is installed (it is commented out in the requirements). `before_send` removes
exception messages, local variables, request data, headers, cookies, query strings, log
arguments and user data, keeping only the stack and the exception type.

**Dependencies.** `requirements.txt` pins each package from the tested version to below the
next major version, and adds `stripe`, `Authlib` and `psycopg[binary]`. `pyproject.toml`
matches it, with `monitoring` and `webhook` extras. `requirements_clean.txt` was a duplicate
that only a test mentioned, so I removed it. `docs/DEPLOYMENT_GUIDE.md` covers local
development, PostgreSQL, Streamlit Community Cloud, the webhook host, Stripe, monitoring,
health checks, backups, a smoke test and rollback.

## Tests

Final run: **253 passed, 18 skipped** (baseline 113 passed, 12 skipped). The 18 skipped are
the PostgreSQL variants, which need `TEST_DATABASE_URL`. Ruff is clean apart from the seven
known errors in `scripts/benchmark.py` and `tests/test_parsers_optional.py`.

New files: `tests/test_migrations_and_store.py` (25), `tests/test_webhook_and_reconcile.py`
(38), `tests/test_analytics_and_admin.py` (12), `tests/test_handover_and_app_platform.py`
(20). They cover migration order and re-runs, legacy databases, CHECK constraints, no
negative balances, concurrent crediting from many SQLite connections, duplicate and
out-of-order webhook events, bad signatures, stale and future timestamps, unpaid and
async-failed sessions, unknown plans, missing emails, deleted accounts, reconciliation dry runs
and `--apply`, the Starlette routes, analytics filtering and the admin figures, Sentry
scrubbing, hand-over expiry and caps, and AppTest runs of the hand-over restore, the admin
page, account deletion, a database outage and the production stop.

`tests/test_accounts_and_billing.py` gains seven tests, six of which run on both backends,
and its PostgreSQL fixture now empties the new tables too. `tests/test_config_and_hygiene.py`
grows from 5 to 43 test cases (validation, templates, `.gitignore`, pins).

Two existing expectations changed deliberately. `test_requirements_are_reproducible` read
`requirements_clean.txt`; it now asserts that file is gone and applies the `file:///` check to
`requirements.txt`. `test_dev_mode_is_off_unless_asked_for` now also clears `APP_ENV`, so a
production setting in the developer's shell cannot change its result. `CheckoutStatus` gained
fields marked `compare=False`, so the existing equality assertions hold unchanged.

## What was checked against real software, and what only with stand-ins

Checked in a throwaway virtual environment outside the repository, with no network calls to
any provider:

- `billing/stripe_gateway.py` against stripe 17.1.0 talking to a local stub HTTP server:
  create, retrieve, list with pagination and price lookup send the expected parameters and
  key. Signatures made by `billing/webhook.py` pass `stripe.Webhook.construct_event`, those
  made by stripe pass ours, and both refuse a 400 s old timestamp.
- psycopg 3.3.10: a refused connection becomes `DatabaseUnavailable` at once, without the
  password in the message, and the next attempt is refused without waiting.
- `webhook_app.py` under uvicorn with SQLite: first delivery credited, repeat reported as
  duplicate, wrong secret and stale timestamp 400, other event types 200; the log holds no
  email address. It imports only Starlette, anyio and python-dotenv.
- The hand-over in a real browser (the app under `streamlit run` with Authlib 1.9.11 and a
  stub OIDC metadata server): pressing Sign in set the cookie before the browser left for
  `/auth/login`; on return the sample paper was open, the cookie was gone, and a reload showed
  the landing page.

Only with fakes or not at all: the migrations, advisory locks and upserts on a real
PostgreSQL server (no server was available; the PostgreSQL tests are written and skip); a
complete Google sign-in, including how Google reports `email_verified`; the hand-over on
Streamlit Community Cloud, which redirects through its own host, and in Safari and Firefox;
`sentry_sdk` (not installed; scrubbing is tested on event dictionaries); and any real Stripe
payment. Note that Streamlit's sign-in also needs `joserfc`, which Authlib 1.9 installs as a
dependency.

## Owner actions

1. Google Cloud Console > APIs & Services (Google Auth Platform): set the OAuth consent
   screen's publishing status to "In production", then Credentials > Create credentials >
   OAuth client ID > Web application, with authorised redirect URIs
   `https://<app>.streamlit.app/oauth2callback` and `http://localhost:8501/oauth2callback`.
2. Neon (or Supabase): create a database, copy the direct connection string with
   `sslmode=require` into `DATABASE_URL`, and run `python scripts/init_db.py` once.
3. Stripe, in test mode first: Product catalogue, two products with one-off GBP prices, their
   IDs in `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`; Developers > API keys into
   `STRIPE_SECRET_KEY`; Developers > Webhooks, endpoint `https://<webhook-host>/stripe/webhook`
   with the four `checkout.session.*` events, its signing secret into `STRIPE_WEBHOOK_SECRET`;
   Settings > Business for the public name and support email. Repeat in live mode.
4. Webhook host (for example a Render Web Service): build
   `pip install -r requirements-webhook.txt`, start
   `uvicorn webhook_app:app --host 0.0.0.0 --port $PORT`, health check path `/health`, and the
   variables `APP_ENV=production`, `DATABASE_URL`, `STRIPE_WEBHOOK_SECRET`, `ANALYTICS_SALT`.
5. Streamlit Community Cloud > the app > Settings > Secrets: the filled-in
   `.streamlit/secrets.toml.example`, with `APP_ENV = "production"`, no `REDPEN_DEV_MODE`, a
   random `ANALYTICS_SALT` and `cookie_secret`, `ADMIN_EMAILS`, `APP_BASE_URL`,
   `CONTACT_EMAIL` and `OPENAI_API_KEY`. Python 3.12 under Advanced settings when deploying.
6. Optional: a Sentry project on the free Developer plan, `sentry-sdk` uncommented in both
   requirements files, `SENTRY_DSN` in both environments.
7. Routine: a weekly `pg_dump` (guide section 8) and
   `python scripts/reconcile_payments.py`, with `--apply` if it reports anything.
8. Legal review: the retention period for `events` and `finding_feedback`, the period for
   purchase records, and a line in the privacy notice on the analytics and on the 15-minute
   in-memory copy kept when a visitor signs in with a document open.

## Requests to the lead

These touch code outside my files. Each is small.

1. **Hand-over for uploads** (`app.py`). In `init_session_state`, add to `defaults`:
   ```python
   "source_document": None,
   ```
   In `load_document`, just before `refresh_findings()`:
   ```python
   # Kept so that start_sign_in can carry the document across the sign-in redirect.
   st.session_state.source_document = None if current_email() else (name, data, label)
   ```
   In `reset_document`, add `st.session_state.source_document = None`.
2. **Sign-in copy** (`render_improve_step`, `app.py` line 1583). Once request 1 is in, replace
   "Signing in reloads the page, so you will need to upload your manuscript again." with
   "Your manuscript stays open while you sign in." and delete the README limitation "Signing
   in reloads the page, so a manuscript uploaded before sign-in must be uploaded again."
3. **Prices on the pricing page** (`render_pricing`, `app.py` line 845): without the overrides
   it looks up the placeholder Price IDs and shows no prices.
   ```python
   pack_lines(load_plans(BILLING_PLANS_PATH, STRIPE_PRICE_IDS).values(), plan_price)
   ```
4. **A filename in the log** (`load_document`, `app.py` line 207). Replace
   `LOGGER.exception("File extraction failed for %s", name)` with
   ```python
   LOGGER.error(
       "File extraction failed (%s, %s)",
       Path(name).suffix.lower() or "no suffix",
       type(exc).__name__,
   )
   ```
   and change `except Exception:` to `except Exception as exc:`. A traceback can also carry
   parser messages that quote the file.
5. **Database outage in `run_rewrite`.** `store.balance` and `store.charge` can raise
   `DatabaseUnavailable` (imported in `app.py` already). Wrap the balance check:
   ```python
   try:
       balance = store.balance(email)
   except DatabaseUnavailable:
       st.warning("Your account cannot be reached just now, so rewriting is paused. "
                  "The checks still work.")
       return
   ```
   and the charge after a successful rewrite, so the customer still sees the work:
   ```python
   try:
       remaining = store.charge(email, min(used, store.balance(email)), reason)
   except DatabaseUnavailable:
       LOGGER.error("A rewrite finished but could not be charged (database unavailable)")
       remaining = None
   ```
   The ledger reason is currently `f"Rewrite: {label.split(' (')[0]}"`, which stores the
   manuscript's section title in the account history. Consider `f"Rewrite ({used:,} words)"`.
6. **Analytics wiring** (all calls are safe to make; none raises or blocks):
   - `render_landing`, first line:
     ```python
     if not st.session_state.get("landing_tracked"):
         st.session_state.landing_tracked = True
         analytics.track("landing_view")
     ```
   - `load_document`: compute
     `file_type = "sample" if label == SAMPLE_NAME else (Path(name).suffix.lstrip(".").lower() or "other")`;
     at the top `analytics.track("upload", current_email(), file_type=file_type, size_kb=len(data) // 1024)`;
     in both failure branches `analytics.track("extract_failed", current_email(), file_type=file_type)`;
     after `refresh_findings()` `analytics.track("report_ok", current_email(), file_type=file_type, findings=len(findings), high=..., medium=..., low=..., words=len(raw_text.split()))`
     with the counts taken from the findings `refresh_findings` stores.
   - `run_rewrite`: `analytics.track("rewrite_attempt", email, words=needed, passages=len(passages))`
     before calling the model; `analytics.track("rewrite_ok", email, words_charged=used, paragraphs=len(items), failed=failed, cut=was_cut)`
     after charging; `analytics.track("rewrite_failed", email, error=type(exc).__name__)` (or
     `error="no_items"`) in the failure branch. Never pass the error message.
   - Once `feedback/rewrite.py` returns token counts (the AI workstream owns it), after the
     charge:
     ```python
     analytics.record_usage(email, used, OPENAI_MODEL, input_tokens, output_tokens,
                            round(input_tokens * OPENAI_INPUT_USD_PER_MTOK
                                  + output_tokens * OPENAI_OUTPUT_USD_PER_MTOK))
     ```
     A price in US dollars per million tokens equals micro-dollars per token, so no other
     factor is needed.
   - `render_finding`, if "useful / not useful" buttons are added:
     ```python
     key = hashlib.sha256(f"{finding.category}|{finding.severity}|{index}".encode()).hexdigest()[:16]
     analytics.record_finding_feedback(key, finding.category, finding.severity, useful, current_email())
     ```
     Never hash or pass the title, detail or quotes.
7. **README** (lines 215–223 and the limitations list): Price IDs now go in
   `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`; payments are also credited by the
   webhook and `scripts/reconcile_payments.py`; the limitation "There is no Stripe webhook..."
   and the future extension "A Stripe webhook, monthly plans, and a hosted database for the
   ledger" are out of date; point to `docs/DEPLOYMENT_GUIDE.md`. I did not edit the README
   because only the `requirements_clean.txt` line was mine, and the README never mentioned it.
8. **Legal pages** (`assets/legal/`): see owner action 8. The terms should also say that a
   refund does not reverse the words automatically.

## Known limitations

- The PostgreSQL code has not run against a real server. Run the skipped tests once with
  `TEST_DATABASE_URL` pointing at a disposable Neon branch before launch.
- The store opens a new connection for each operation. Over TLS to a hosted database that adds
  latency to each page view; a connection pool would help if it shows.
- The hand-over lives in one process's memory. It is lost on restart and would not work across
  several replicas; Community Cloud runs one.
- Refunds (`charge.refunded`) are not handled, so a refund leaves the words in the account.
- A deleted account that signs in again gets a new free trial, because nothing links the email
  to the old account.
- Events and feedback are kept until deleted by hand.
