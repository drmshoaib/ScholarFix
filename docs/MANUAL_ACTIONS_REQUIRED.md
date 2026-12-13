# Manual actions required

12 December 2026. Everything here needs an account, a decision or a person, so code cannot do it. The items are in the order they depend on each other, grouped by service. Three of them hold up taking money: the legal placeholders (section 9), a Stripe test-mode purchase end to end (section 7) and the OpenAI quality check (section 5). `docs/DEPLOYMENT_GUIDE.md` has the detail behind each section; this list says what to set and how to check it. Never paste a secret into a commit, an issue or a chat.

## 1. Repository

- [x] Push `launch/phase1` to `origin`. Done on 12 December 2026 with the owner's authorisation.
- [x] Merge `launch/phase1` into `main`. Done on 12 December 2026 with the owner's authorisation, as PR #1 (https://github.com/drmshoaib/ScholarFix/pull/1, merge commit `e33df15`). PR #2 followed the same day (merge commit `b22383d`): a sign-in that cannot start is now reported in a toast, so the header keeps its layout.
- [x] Verify the "tests" run for the branch (`.github/workflows/tests.yml`). Done: run 48956803480 at `e4cdcbf` is green (https://github.com/drmshoaib/ScholarFix/actions/runs/48956803480), with 1004 passed and 1 skipped (the LibreOffice round trip) and lint passing. All 62 PostgreSQL cases ran against a real PostgreSQL 16 server, so ACC-3 is fixed. Two earlier runs failed and were fixed (`4fb90e7`, `e4cdcbf`); `docs/TEST_REPORT.md` describes them. The runs on `main` after the merges are green too: 48958846758 at `e33df15` and 48971503013 at `b22383d`.
- [ ] Optional: run the PostgreSQL cases against the production provider (Neon or Supabase), as in section 11.
- [ ] Confirm `AGENTS.md` and `.claude/` stay out of the commit (they are untracked, by design).

## 2. PostgreSQL (Neon or Supabase)

- [ ] Create a project and database. Copy the direct (unpooled) connection string with `sslmode=require`. Neon is the simpler choice for low traffic; Supabase pauses idle free projects.
- [ ] Create the tables from your own machine:
  ```
  DATABASE_URL='postgresql://...' python scripts/init_db.py --check
  DATABASE_URL='postgresql://...' python scripts/init_db.py
  ```
  The schema is at version 5 (`LATEST_VERSION` in `accounts/migrations.py`; version 5 adds `refunds_before_credit`). Verify: the second command prints "Applied migrations 1 to 5. Schema is at version 5." and a re-run prints "Nothing to do. Schema is at version 5."
- [ ] On PostgreSQL 15 and later, only the database owner may create tables in the `public` schema unless granted. Neon's and Supabase's default roles can. If the role in `DATABASE_URL` is a separate one, run, as the owner: `GRANT CREATE ON SCHEMA public TO <role>;`. Without it `init_db.py` and the app's first start fail with a permission error.
- [ ] Create a second, throwaway database (a Neon branch will do) for the staging deployment in section 6, and for the PostgreSQL tests in section 11.
- [ ] Note the provider, region and backup window for the privacy notice, and take a first backup (`docs/DEPLOYMENT_GUIDE.md`, section 8).

## 3. Streamlit Community Cloud (the app)

- [x] share.streamlit.io: the app is deployed from branch `main` at https://scholarfix.streamlit.app, and the live site shows the merged pages. Sections 4 and 8 need this URL.
- [ ] Under the app's Advanced settings, confirm Python 3.12, the version CI uses.
- [ ] Confirm `packages.txt` (`fonts-dejavu-core`) is picked up, so the clean rewrite PDF keeps Greek letters and accents.
  Verify: after a rewrite, the clean PDF shows α, é and Ł without boxes.

## 4. Google sign-in

Sign-in and sign-up are one step: the first Google sign-in opens the account and grants the free trial. Until this section is done, pressing Sign in on the live site shows "Sign-in is not available yet".

- [ ] Set `DATABASE_URL` (section 2) before switching sign-in on. Without it the app keeps accounts in a file inside Streamlit's container, which is wiped on every redeploy or restart: accounts and their words would be lost, and the free trial could be claimed again.
- [ ] Google Cloud Console > APIs & Services > OAuth consent screen (Google Auth Platform): set the app name, support email, the `openid`, `email` and `profile` scopes, and the privacy and terms links. Set the publishing status to "In production"; in "Testing" only listed test users can sign in.
- [ ] Credentials > Create credentials > OAuth client ID > Web application. Authorised redirect URIs: `https://<app>.streamlit.app/oauth2callback` and, for local work, `http://localhost:8501/oauth2callback`.
- [ ] Put the client in the Streamlit secrets (section 8), in the `[auth]` block: `redirect_uri`, `cookie_secret`, `client_id`, `client_secret`, `server_metadata_url`. Generate `cookie_secret` with `python -c "import secrets; print(secrets.token_urlsafe(48))"`; the app refuses to start in production with a placeholder or fewer than 32 characters.
  Verify: Sign in with a Google account. The account menu shows 1,000 free words.

## 5. OpenAI

- [ ] platform.openai.com > Billing: add credit, set a monthly budget and usage alerts.
- [ ] Settings > Data controls: confirm sharing of API data for model improvement is off. Accept OpenAI's data processing addendum; decide whether to ask for zero data retention.
- [ ] Choose the model. The default is `OPENAI_MODEL=gpt-4o`; `gpt-4o-mini`, `gpt-4.1` and `gpt-4.1-mini` are priced in `config.py`. Costs are in `docs/UNIT_ECONOMICS.md`. Test a reasoning model (gpt-5.x) for `temperature` support before choosing one.
- [ ] Put `OPENAI_API_KEY` in the Streamlit secrets.
- [ ] Rewrite the sample paper and two or three real papers (plain text and LaTeX). Read the rewrites and note how often paragraphs are kept unrewritten. These figures replace the assumed rates in `docs/UNIT_ECONOMICS.md`.
  Verify: the admin page (`?page=admin`) shows AI cost per 1,000 words.

## 6. Webhook host (Render, Cloud Run or similar)

- [ ] Create a web service from the repository. Build: `pip install -r requirements-webhook.txt`. Start: `uvicorn webhook_app:app --host 0.0.0.0 --port $PORT`. Health check path: `/health`.
- [ ] Set `DATABASE_URL`, `STRIPE_WEBHOOK_SECRET`, `ANALYTICS_SALT` (the same value as the app), `APP_ENV`, and optionally `SENTRY_DSN`. For the test-mode stage use `APP_ENV=development` and the staging database; for live use `APP_ENV=production`. Production ignores test-mode events. The service needs no Stripe API key, only the signing secret.
  Verify: `https://<webhook-host>/health` returns `{"status": "ok", "database": "ok", "backend": "postgresql", "configured": true}`. With `APP_ENV=production` the service refuses to start, and exits with a message naming the setting, if `DATABASE_URL` is missing or is not a PostgreSQL URL, or if `STRIPE_WEBHOOK_SECRET` is missing. It never falls back to a local SQLite file there. If the host shows the service failing at start-up, read its log for that message first. In development it uses SQLite when `DATABASE_URL` is blank.

## 7. Stripe, test mode first

Use a staging deployment of the app and webhook with `APP_ENV=development`, a `sk_test_` key and no `REDPEN_DEV_MODE`. Production refuses a test key.

- [ ] Stripe Dashboard, test mode > Product catalogue: create two products with one-off GBP prices, 10,000 words and 50,000 words (`docs/UNIT_ECONOMICS.md` recommends £9 and £29, VAT-inclusive; the decision is yours). Copy each Price ID into `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`.
- [ ] Developers > API keys: copy the secret key into `STRIPE_SECRET_KEY`. A restricted key needs write access to Checkout Sessions and read access to Prices.
- [ ] Developers > Webhooks > Add endpoint: URL `https://<webhook-host>/stripe/webhook`, and these five events only: `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.refunded`. Without the last, refunds do not remove words.
- [ ] Reveal the endpoint's signing secret (`whsec_...`) and put it in `STRIPE_WEBHOOK_SECRET` on the webhook host and in the Streamlit secrets.
- [ ] Settings > Business: public name, support email, statement descriptor. Settings > Customer emails: switch on receipts.
- [ ] Make a test purchase with card `4242 4242 4242 4242`, any future expiry and any CVC.
  Verify: the balance rises once by 10,000 words; Developers > Webhooks > the endpoint shows `checkout.session.completed` delivered with 200; `python scripts/reconcile_payments.py` (with the test key and staging `DATABASE_URL`) prints "Every paid session is credited. Nothing to do."
- [ ] Repeat the purchase and close the tab before returning: the webhook should credit it. Resend the event from the dashboard: no second credit.
- [ ] Refund the test payment in full from the dashboard.
  Verify: the endpoint shows `charge.refunded` delivered with 200, and the account history shows "Refund: N unused words removed".
- [ ] Refund before credit: disable the webhook endpoint, buy a pack and close the tab before returning, refund the payment in the dashboard, then enable the endpoint again and run `python scripts/reconcile_payments.py --apply`.
  Verify: it reports the session as "refunded before credit", and the balance does not rise (the history shows the purchase and its refund together). Resending `checkout.session.completed` from the dashboard adds nothing.
- [ ] Cancel a checkout partway. Verify: "You have not been charged" and no words added.
- [ ] Then live mode: repeat the product, key, endpoint and signing-secret steps in live mode, set `APP_ENV=production` on the app and the webhook host, and replace all five values together (`STRIPE_SECRET_KEY`, both Price IDs, `STRIPE_WEBHOOK_SECRET`). Make one real purchase of the smallest pack, then refund it.
- [ ] Decide the refund policy and, for UK and EU consumers, how the checkout obtains the buyer's express consent to immediate supply (the 14-day right to cancel). The checkout does not collect it today. Take advice before the first sale.
- [ ] Watch for disputes (`charge.dispute.created`) in the dashboard. The app does not handle them; adjust the ledger by hand if one is lost.
- [ ] Schedule `python scripts/reconcile_payments.py` weekly and after any webhook outage; add `--apply` if it reports anything. Run it with the live key, `APP_ENV=production` and the live `DATABASE_URL`.

## 8. Streamlit secrets and production settings

Streamlit Community Cloud > the app > Settings > Secrets: paste the filled-in `.streamlit/secrets.toml.example`. Write every value in quotes, keep top-level keys above the `[auth]` line, and do not set `REDPEN_DEV_MODE`.

- [ ] `APP_ENV = "production"`.
- [ ] `APP_BASE_URL = "https://<app>.streamlit.app"` (or your custom address). It must be https and not localhost; Stripe sends customers back to it.
- [ ] `ANALYTICS_SALT`: a random string of at least 16 characters (`python -c "import secrets; print(secrets.token_urlsafe(32))"`). Keep it fixed for ever: changing it splits the analytics history and makes the free-trial records unrecognisable, so deleted accounts could claim a second trial.
- [ ] `ADMIN_EMAILS`: your Google address (comma-separated for several).
- [ ] `CONTACT_EMAIL`: the support address shown on the legal pages and footer.
- [ ] `CROSSREF_MAILTO`: a monitored address. It moves reference lookups to Crossref's polite pool (three at a time instead of one). The start-up check does not require it.
- [ ] `DATABASE_URL`, `STRIPE_*` and `OPENAI_*` from sections 2, 5 and 7.
- [ ] Optional: `UNCHARGED_REWRITES_PER_HOUR` (default 10; 0 turns it off), the number of rewrite requests an account may make in an hour that end with no words charged.
- [ ] Optional: `SENTRY_DSN`. Create a Sentry project, uncomment `sentry-sdk` in `requirements.txt` and `requirements-webhook.txt`, and set the DSN in both places. Confirm Sentry's data region and DPA.
  Verify: the app starts without the "configuration" stop page; `https://<app>.streamlit.app/_stcore/health` returns `ok`; the admin page opens for your address and says "This page does not exist" for any other.

## 9. Legal pages

- [ ] Replace the `[OWNER: ...]` placeholders in `assets/legal/privacy.md`: operator legal name, address, company number, effective date and supervisory authority. In `assets/legal/terms.md`: the same, plus refund policy, liability cap, and governing law and courts. This blocks production: with `APP_ENV=production` the app refuses to start while any page outside its editor comment still holds `[OWNER:`, and the stop page names the files. In development it only logs a warning.
- [ ] Remove the editor comment at the top of each file once the notes in it are settled, and delete the "Error reports" paragraph in the privacy notice if you do not use Sentry.
- [ ] Update `tests/test_legal_pages.py`: several tests assert that the placeholders are present, as a launch reminder (`test_owner_placeholders_are_marked_and_limited`, `test_terms_leave_refund_liability_and_law_to_the_owner`, `test_privacy_notice_covers_what_the_app_does`). After filling them they should assert that none remain. `test_the_shipped_pages_are_checked` follows the files and needs no change.
- [ ] Have both pages reviewed by a solicitor. Points they should settle: retention periods for purchase records, `events` and `finding_feedback`; the refund and right-to-cancel wording, including that a refund removes the unspent words of the pack; the ICO data protection fee; an EU representative if you serve EU users without an EU establishment; and your DPAs with OpenAI, Stripe, Google, the database host and Streamlit.
- [ ] Decide VAT handling with an accountant (UK registration threshold £90,000; EU digital sales are taxed where the customer lives).
  Verify: open Privacy and Terms in the app; no `[OWNER: ...]` text shows.

## 10. Word file

- [ ] Make a tracked-changes file (the command is in `docs/work/C-rewriting.md`, owner action 2) or download one from the sample paper's Download step, and open it in Microsoft Word.
  Verify: Review > Show Markup lists changes by author "ScholarFix"; Accept All gives the rewrite and Reject All gives the original; Greek letters and symbols display. Also open it in LibreOffice if you can; that enables the one skipped test.

## 11. Tests against real PostgreSQL

- [x] The CI run in section 1 is green and covers the PostgreSQL 16 service container only.
- [ ] Optionally, run the PostgreSQL cases against the throwaway database from section 2, which is the provider and version production uses. Install the requirements (`pip install -r requirements.txt -r requirements-webhook.txt pytest httpx`). The tests empty these tables (`ledger`, `pending_checkouts`, `accounts`, `purchases`, `usage`, `events`, `finding_feedback`, `trial_grants`, `refunds_before_credit`), so never point them at production:
  ```
  TEST_DATABASE_URL='postgresql://USER:PASSWORD@HOST/DBNAME?sslmode=require' SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q -rs tests/test_accounts_and_billing.py tests/test_webhook_and_reconcile.py tests/test_postgres_dialect.py
  ```
  Verify: no failures and no skips.
- [ ] The database role in `DATABASE_URL` needs `CREATE` on schema `public` (section 2). CI uses the superuser of its own throwaway server, so it does not test this.

## 12. Dependencies and browser checks

- [ ] In a clean virtual environment: `pip install pip-audit && pip-audit -r requirements.txt -r requirements-webhook.txt`. Fix or accept each result. Consider a lock file (`pip-compile` or `uv pip compile`).
- [ ] SEC-20, Secure flag on cookies. Streamlit sets its sign-in cookies without `Secure`, and no setting changes that. Serve only over HTTPS and add HSTS on any host you control. In the browser's developer tools (Application > Cookies) on the live site, confirm the cookies are sent only over HTTPS.
- [ ] SEC-7. On the live site, before sign-in, only `_streamlit_xsrf` should be set; `_streamlit_user`, `_streamlit_user_tokens` and `scholarfix_handover` appear only around sign-in; and the Network tab shows no request to `data.streamlit.io`.

## 13. Monitoring and routine

- [ ] Point an external monitor (UptimeRobot, Better Stack) at `https://<app>.streamlit.app/_stcore/health` and `https://<webhook-host>/health`. Community Cloud puts idle apps to sleep, so the app URL will sometimes fail to answer.
- [ ] Schedule a weekly `pg_dump` (`docs/DEPLOYMENT_GUIDE.md`, section 8) and before each release that adds a migration. Keep dumps encrypted and outside the repository.
- [ ] Choose a retention period for `events` and `finding_feedback`; nothing deletes them automatically.
- [ ] After deployment, run the smoke test in `docs/DEPLOYMENT_GUIDE.md`, section 9.
