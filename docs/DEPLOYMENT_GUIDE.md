# Deployment guide

ScholarFix runs as two processes that share one PostgreSQL database. The Streamlit app
(`app.py`) serves customers. A small webhook service (`webhook_app.py`) receives payment
notices from Stripe, because a Streamlit app cannot accept incoming HTTP requests. Free checks
work without either a database or Stripe; sign-in, the word ledger and payments need both.

Every setting is an environment variable. `.env.example` lists them all with a note on each,
and `.streamlit/secrets.toml.example` shows the same settings in the form Streamlit Community
Cloud expects. When the app starts with `APP_ENV=production` it checks its settings and stops
with a list of what is missing or unsafe, without printing any secret value.

## 1. Local development

Use Python 3.12 (3.10 or later works).

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
streamlit run app.py
```

`.env.example` leaves development sign-in off. For local work, set `REDPEN_DEV_MODE=true` in
your `.env`: it signs every visitor in as one shared test account. It takes effect only when
`APP_BASE_URL` is a localhost address (`localhost`, `127.0.0.1` or `[::1]`, which the example's
`http://localhost:8501` is) and `APP_ENV` is not `production`; anywhere else the app ignores it
and logs a warning. Locally the ledger is a SQLite file at `~/.scholarfix/scholarfix.db` (or
`SCHOLARFIX_DB_PATH`), and in development mode the account menu can add test words. No credentials are needed for the free checks. AI rewriting needs `OPENAI_API_KEY`, and
the test-words button means you can try it without Stripe.

To try real Google sign-in locally, leave `REDPEN_DEV_MODE=false`, copy
`.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`, keep only the `[auth]` block
and set its `redirect_uri` to `http://localhost:8501/oauth2callback` (add the same address to
the Google OAuth client).

To try payments locally, use Stripe test mode throughout (section 5): a `sk_test_` key, test
Price IDs in `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`, and the Stripe CLI to
forward webhooks:

```bash
python webhook_app.py                                  # listens on PORT, default 8000
stripe listen --forward-to localhost:8000/stripe/webhook
```

`stripe listen` prints a `whsec_` signing secret for the session; put it in
`STRIPE_WEBHOOK_SECRET` and restart `webhook_app.py`. Events sent with `stripe trigger` are
ignored, because they carry no `plan_id`; buy a pack in the app with Stripe's test card
`4242 4242 4242 4242` (any future expiry date, any CVC) instead.

Tests: `pip install pytest httpx` then `python -m pytest`. The PostgreSQL variants run only
when `TEST_DATABASE_URL` names a disposable database, which they empty.

GitHub Actions runs the whole suite and the lint check on every push and pull request
(`.github/workflows/tests.yml`), with a throwaway PostgreSQL 16 server, so the PostgreSQL
variants run there; the job fails if they are skipped. It needs no secrets and calls no
outside service. Production may run a newer PostgreSQL than 16 (Neon's default is often
newer); to test that version, change `image: postgres:16` in the workflow.

## 2. Database

Production needs PostgreSQL, because Streamlit Community Cloud does not keep files between
restarts. Neon (neon.tech) and Supabase (supabase.com) both offer a free plan that is large
enough to start with; check their current limits before choosing. Supabase pauses free
projects after a period without activity, which would stop sign-in and payments until the
project is resumed, so Neon is the simpler choice for a low-traffic launch.

1. Create a project and a database, and copy the direct (unpooled) connection string with
   `sslmode=require`. The app opens one connection per operation and does not need a pooler,
   and the pooled variant has not been tested.
2. Create the tables from your own machine:

   ```bash
   DATABASE_URL='postgresql://...' python scripts/init_db.py --check   # what would run
   DATABASE_URL='postgresql://...' python scripts/init_db.py           # apply
   ```

   The script applies numbered migrations and records them in `schema_migrations`. It is
   safe to run again; a second run reports "Nothing to do". The app and the webhook service
   also apply missing migrations when they first connect, under a PostgreSQL advisory lock,
   so two processes starting together do not collide.
3. Put the same `DATABASE_URL` in the app's secrets and in the webhook service's environment.

Migrations only add tables, columns and indexes, so the previous release of the code keeps
working against a newer schema. Never edit an applied migration; add a new one to
`accounts/migrations.py`.

If the database cannot be reached, the app waits at most `DATABASE_CONNECT_TIMEOUT` seconds
(default 5), then carries on with free checks only and tells signed-in users that their
account cannot be reached. It tries again after 20 seconds.

## 3. Streamlit Community Cloud

1. In Google Cloud Console, under APIs & Services, configure the OAuth consent screen (app
   name, support email, the `openid`, `email` and `profile` scopes) and set its publishing
   status to "In production"; while it is "Testing", only listed test users can sign in.
   Then create an OAuth client of type "Web application" with the authorised redirect URI
   `https://<your-app>.streamlit.app/oauth2callback`.
2. Deploy the repository from share.streamlit.io with `app.py` as the main file and Python
   3.12 under Advanced settings. Community Cloud installs the system packages listed in
   `packages.txt` at the repository root. It holds `fonts-dejavu-core`, which gives the clean
   rewrite PDF a font with Greek letters, accented names and mathematical symbols; without it
   that PDF falls back to Times, which drops some of them.
3. In the app's Settings > Secrets, paste the filled-in `.streamlit/secrets.toml.example`.
   Generate `cookie_secret` and `ANALYTICS_SALT` with
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`. In production the app
   refuses to start if `cookie_secret` is a placeholder or shorter than 32 characters, and
   if `ANALYTICS_SALT` is shorter than 16. Keep `ANALYTICS_SALT` fixed afterwards: changing
   it splits every user's analytics history in two and makes the stored free-trial records
   unrecognisable, so deleted accounts could claim the trial again.

Community Cloud copies each top-level secret that is a string or a number into the
environment before the app starts, which is how the app reads `DATABASE_URL`,
`STRIPE_SECRET_KEY` and the rest. Write every value in quotes: TOML booleans (`true`) are not
copied. Keep the top-level keys above the `[auth]` line, because anything below it belongs to
the `[auth]` section. The `[auth]` block itself stays in `st.secrets`, where `st.login` reads
it.

Settings that must be right in production: `APP_ENV = "production"`, no `REDPEN_DEV_MODE`,
`APP_BASE_URL` set to the app's `https://` address, and `ADMIN_EMAILS` set to the Google
address that should see `?page=admin`. Also set `CONTACT_EMAIL` (shown on the legal pages)
and `CROSSREF_MAILTO`, a monitored address that moves reference lookups to Crossref's polite
pool (three requests at a time instead of one); the start-up check warns about the first and
does not check the second.

The legal pages in `assets/legal` hold `[OWNER: ...]` placeholders for facts only the owner
can supply: the operator's name, address and company number, the effective date, the refund
policy, the liability cap, the governing law and the supervisory authority. In production the
app refuses to start while any of them remains outside the editor comments, and names the
files. Fill them in, and have the pages reviewed, before the first deployment with
`APP_ENV=production`.

Streamlit sets its sign-in cookies without the `Secure` flag, and no setting changes that
(SEC-20). Serve the app only over HTTPS, which Community Cloud does, and confirm in the
browser's developer tools on the live site that the cookies are sent only over HTTPS.

## 4. Webhook service

`webhook_app.py` is a Starlette app with two routes: `POST /stripe/webhook` and
`GET /health`. It needs `requirements-webhook.txt` only (Starlette, Uvicorn, python-dotenv and
psycopg); it does not need Streamlit, the Stripe SDK or a Stripe API key. Its environment:

| Variable | Value |
| --- | --- |
| `APP_ENV` | `production` (it then ignores test-mode events) |
| `DATABASE_URL` | the same URL as the app |
| `STRIPE_WEBHOOK_SECRET` | the endpoint's signing secret, `whsec_...` |
| `ANALYTICS_SALT` | the same value as the app |
| `SENTRY_DSN` | optional |
| `PORT` | set by most hosts; default 8000 |

Start command: `uvicorn webhook_app:app --host 0.0.0.0 --port $PORT` (or
`python webhook_app.py`). Build command: `pip install -r requirements-webhook.txt`.

With `APP_ENV=production` the service refuses to start, and logs which setting is wrong, if
`DATABASE_URL` is missing or is not a PostgreSQL URL, or if `STRIPE_WEBHOOK_SECRET` is
missing. It never falls back to a local SQLite file in production: a payment credited there
would never reach the app. In development it uses SQLite when `DATABASE_URL` is blank, as the
app does.

Hosts with a free tier that suit it include Render (a Web Service from the repository) and
Google Cloud Run (from a container or source). Free Render services stop after a period
without traffic and take some seconds to start again; Stripe retries a delivery that times out
or fails, with growing gaps, for up to three days in live mode, and the app also credits a
payment when the customer returns from Stripe or presses "Refresh my balance", so a slow first
delivery does not lose a payment. Check each host's current terms before choosing.

The service refuses unsigned or wrongly signed requests (400), requests signed more than five
minutes ago or ahead (400), and bodies over 512 KiB (413). It answers 200 to event types it
does not handle, 503 when the database is down (Stripe then retries), and logs session ids
and outcomes, never email addresses.

## 5. Stripe

Do everything in test mode first, then repeat it in live mode.

Test mode needs `APP_ENV=development` on both the app and the webhook host, because production
refuses a `sk_test_` key and the production webhook ignores test-mode events. Run test mode as
a staging deployment (ideally with its own database, such as a Neon branch), leave
`REDPEN_DEV_MODE` unset so that real Google sign-in is used, and change `APP_ENV` to
`production` together with the live key, live Price IDs and live signing secret when you go live.

1. Products: in the Stripe dashboard, under Product catalogue, create one product per pack in
   `assets/billing_plans.json` (10,000 words and 50,000 words) with a one-off price in GBP.
   Copy each Price ID (`price_...`) into `STRIPE_PRICE_PACK_SMALL` and
   `STRIPE_PRICE_PACK_LARGE`. The price shown to customers is read from Stripe.
2. API key: under Developers > API keys, copy the secret key. Use a restricted key if you
   prefer; it needs write access to Checkout Sessions and read access to Prices. The app
   refuses a `sk_live_` key unless `APP_ENV=production` and a `sk_test_` key when it is.
3. Webhook endpoint: under Developers > Webhooks (shown in Workbench as event destinations),
   add an endpoint with the URL `https://<webhook-host>/stripe/webhook`, your account's
   events, and these five events only:
   - `checkout.session.completed`
   - `checkout.session.async_payment_succeeded`
   - `checkout.session.async_payment_failed`
   - `checkout.session.expired`
   - `charge.refunded`
4. Signing secret: open the endpoint, reveal the signing secret and put it in
   `STRIPE_WEBHOOK_SECRET` on the webhook host and in the app's secrets (the app does not use
   it, but its start-up check expects it whenever payments are on).
5. Business settings: set the public business name, support email and statement descriptor
   under Settings > Business, and the customer emails for successful payments under
   Settings > Customer emails, so customers receive a Stripe receipt.

Test and live mode have separate keys, Price IDs, endpoints and signing secrets. Switching to
live means replacing all five values together.

Every payment is credited by one function, keyed on the Checkout Session id, whichever of the
three routes reaches it first: the customer's return to the app, the webhook, or the
reconciliation script. A session is credited at most once. To check for missed payments:

```bash
python scripts/reconcile_payments.py              # report only
python scripts/reconcile_payments.py --apply      # credit what is missing
```

It needs `STRIPE_SECRET_KEY`, `DATABASE_URL` and `APP_ENV`, and prints session ids, never
email addresses. With `APP_ENV=production` it refuses to run without `DATABASE_URL`. Run it
after any webhook outage, and weekly as routine.

A purchase marked credited is done, even when its account has since been deleted and its
ledger removed, so the script does not list it. A paid session whose account was deleted
before it was ever credited is listed as `deleted_account` and needs a refund from the Stripe
dashboard.

Refunds are made in the Stripe dashboard. The `charge.refunded` event records the refund
against the purchase (`refunded_amount`, `refunded_words` and `refunded_at` in `purchases`)
and removes the words it covers from the balance: the whole pack for a full refund, and the
pack's words in proportion to the amount for a partial one, rounded down. Words already spent
are not taken back, so the balance never goes below zero, and the ledger shows "Refund: N
unused words removed". The event carries the total refunded so far, so a repeated, late or
second partial refund removes only what is new. The purchase is matched by its PaymentIntent,
which the app records when it credits the payment.

A refund can arrive before the payment is credited, for example when the owner refunds a
customer whose webhook never arrived. Stripe still reports that Checkout Session as paid, so
the refund is kept in `refunds_before_credit` under its PaymentIntent (answered with 200,
"unknown payment"). If the payment is credited later, by a late webhook, the buyer's return or
reconciliation, the refund is applied in the same transaction: the ledger shows the purchase
and "Refund: N unused words removed" together, and a full refund adds no words. Reconciliation
reports such a session as "refunded before credit". A refund of a payment credited by a
release older than migration 4, whose purchase has no PaymentIntent, is kept but never
matched; adjust that ledger by hand. Disputes
(`charge.dispute.created`) are not handled: watch for them in the dashboard and adjust the
ledger by hand if the dispute is lost.

## 6. Error monitoring

Error monitoring is optional and off until `SENTRY_DSN` is set. To turn it on, create a
project on Sentry's free Developer plan (sentry.io), uncomment `sentry-sdk` in
`requirements.txt` (and `requirements-webhook.txt` for the webhook host) and set `SENTRY_DSN`
in both places. Events are scrubbed before they leave the process: exception messages, local
variables, request bodies, headers, cookies, query strings and log arguments are removed, so
a report shows where an error happened but not the manuscript or the user. Performance
tracing is off.

## 7. Health checks

| Process | URL | Healthy response |
| --- | --- | --- |
| Streamlit app | `https://<your-app>.streamlit.app/_stcore/health` | 200, body `ok` |
| Webhook service | `https://<webhook-host>/health` | 200, `{"status": "ok", "database": "ok", "backend": "postgresql", ...}` |

The webhook health check returns 200 whenever the process runs, with `"database":
"unavailable"` or `"error"` when PostgreSQL does not answer and `"configured": false` when
`STRIPE_WEBHOOK_SECRET` is missing, so a host does not restart it because of a database
outage. `"backend"` names the database the payments go to; in production it must be
`"postgresql"`. An external monitor (UptimeRobot, Better Stack and others have free plans) can watch
both URLs. Community Cloud puts apps without traffic to sleep, and a sleeping app does not
answer the health URL until someone opens it.

## 8. Backups and restore

Take a logical backup at least weekly and before each release that adds a migration. Use a
`pg_dump` at least as new as the server:

```bash
pg_dump "$DATABASE_URL" --format=custom --no-owner --file="scholarfix-$(date +%F).dump"
```

The dump holds customer email addresses and purchase records. Keep it encrypted and outside
the repository (`*.dump` is git-ignored). Neon and Supabase also keep their own backups or
restore points, with a window that depends on the plan.

To restore into an empty database:

```bash
pg_restore --no-owner --dbname "$TARGET_DATABASE_URL" scholarfix-YYYY-MM-DD.dump
python scripts/init_db.py --check                # with DATABASE_URL set to the target
```

Restore into a new database, check it, then point `DATABASE_URL` at it, rather than
restoring over the live one. After a restore, run `scripts/reconcile_payments.py --apply
--days 30` so that payments made since the backup are credited again.

## 9. Production smoke test

After each deployment:

1. Open `/_stcore/health` and the webhook `/health`; both should report healthy, and the
   webhook should show `"database": "ok"` and `"backend": "postgresql"`.
2. Open the app signed out and run the sample paper. It should need no account.
3. Sign in with Google. The account menu should show the free trial words.
4. Open `?page=admin` with an address in `ADMIN_EMAILS`. It should count your sign-in. Open it
   with another account; it should say the page does not exist.
5. Buy the smallest pack with a real card. The balance should rise when you return from
   Stripe; the endpoint's page in Stripe should show the webhook deliveries with 200
   responses; `scripts/reconcile_payments.py` should report nothing to do. Refund the payment
   in Stripe afterwards if you wish.
6. Signed out, open the sample paper, then upload a manuscript, and sign in each time. The
   document should still be open when you return from Google. The hand-over is kept in the
   app's memory for 15 minutes, so a restart or a slow sign-in means uploading again.
7. In the browser's developer tools, check that no request goes to `data.streamlit.io` and
   that only the cookies named in the privacy notice are set.

Before each release, in a clean virtual environment, run
`pip install pip-audit && pip-audit -r requirements.txt -r requirements-webhook.txt` and read
the result (SEC-19).

## 10. Rollback

The app deploys from a branch. To roll back, revert the release commit and push
(`git revert <commit> && git push`); Community Cloud redeploys within a few minutes. Redeploy
the webhook service from the same commit. Because migrations only add to the schema, the
previous code runs against the current database, so a rollback never needs a database change.
Do not drop tables or delete rows to undo a release; if data was damaged, restore a backup
into a new database as in section 8.
