# Commercial launch checklist

12 December 2026. Each item carries its state. **Done in code** means built and covered by the test suite (942 passed, 63 skipped locally; 1004 passed, 1 skipped on GitHub Actions; see `docs/TEST_REPORT.md`) and still needs a check against the real service. **Owner action** means only the owner can do it; the steps are in `docs/MANUAL_ACTIONS_REQUIRED.md`. **Not done** means neither code nor owner has done it, and it is either a decision or later work.

Ticked boxes are done in code. Unticked boxes are open. The independent acceptance review (`docs/ACCEPTANCE_REVIEW.md`) found sixteen issues; fifteen are fixed and one is partly fixed (ACC-1). The branch was merged into `main` on 12 December 2026 (PR #1, merge commit `e33df15`), and CI is green on `main` with the PostgreSQL cases run. Before taking money: the legal placeholders, a Stripe test-mode purchase end to end and the OpenAI quality check on a funded account. Each is marked below.

## 1. Technical readiness

- [x] Free checks work with no account and no database. **Done in code.**
- [x] Accounts, a word ledger and a free trial of 1,000 words (once per email, kept through deletion). **Done in code.**
- [x] Versioned, additive migrations (five so far; the schema is at version 5) and `scripts/init_db.py`. **Done in code.**
- [x] A GitHub Actions workflow runs the suite and `ruff` against PostgreSQL 16, and fails if a PostgreSQL case skips. A READ COMMITTED isolation fault in the PostgreSQL path is fixed. **Done** (ACC-3): run 48956803480 at `e4cdcbf` is green.
- [x] The migrations and the 62 PostgreSQL test variants run on a real PostgreSQL 16 server in CI (1004 passed, 1 skipped, the LibreOffice round trip). **Done** (ACC-3).
- [ ] The same checks against the production provider (Neon or Supabase). **Owner action, optional** (section 11 of the manual actions).
- [ ] The database role has `CREATE` on schema `public` (PostgreSQL 15 and later). **Owner action** (section 2).
- [x] Production start-up stops on missing or unsafe settings and lists them without values, including legal pages that still hold `[OWNER:` placeholders. **Done in code.**
- [x] The webhook service in production refuses to start without `DATABASE_URL` (PostgreSQL) or `STRIPE_WEBHOOK_SECRET`, and never uses SQLite there. **Done in code** (ACC-5).
- [x] `REDPEN_DEV_MODE` works only on localhost and outside production. **Done in code.**
- [x] Upload limits (pages, characters, unpacked size, LaTeX size) with plain messages. **Done in code.**
- [x] Hostile input checked: slow patterns, zip bombs, entity expansion, Markdown and HTML injection, SQL injection. **Done in code.**
- [x] OpenAI client with timeout, retries, quota handling, cost recording and a per-request word cap. **Done in code.**
- [x] Rewrite validation, injection guard and charging by reservation. **Done in code.** Validation rejects changed signs, comparisons, same-unit order and dropped repeats; numbers of different units may still move past each other (ACC-1, partly fixed).
- [x] No charge for passages a rewrite returns unchanged, and a limit of `UNCHARGED_REWRITES_PER_HOUR` (10) rewrite requests an hour per account that end with no charge. **Done in code** (ACC-13, ACC-7).
- [ ] Rewrites measured on a funded OpenAI account: rejection rate, cost per 1,000 words, quality. **Owner action.** **Blocks taking money.**
- [x] Extraction rated good, fair or poor; findings softened when the text was not read cleanly. **Done in code.**
- [x] References never cited are reported for author-year manuscripts as well as numeric ones. **Done in code** (ACC-6).
- [ ] Extraction tried on real journal PDFs, including two-column layouts. **Not done.** Needs real manuscripts; start in phase 2.
- [x] Tracked-changes Word file built with valid revision markup and verified by unzipping and parsing. **Done in code.**
- [ ] The Word file opened in Microsoft Word. **Owner action** (section 10).
- [x] Sign-in hand-over keeps the open manuscript across the Google redirect. **Done in code**, checked once in a local browser with a stub identity provider.
- [ ] The hand-over checked on Streamlit Community Cloud, Safari and Firefox. **Owner action** (smoke test, step 6).
- [ ] Real Google sign-in, including `email_verified`. **Owner action** (section 4).
- [x] Dependencies bounded to the tested version and the next major release. **Done in code.**
- [ ] `pip-audit` run and results read. **Owner action** (section 12).
- [ ] A lock file for reproducible installs. **Not done.**
- [x] Mobile layout at 375 px (the workspace top bar wraps on a phone), focus rings, contrast above 4.5:1. **Done in code.** A screen reader was not tried.
- [x] "New document" clears every key derived from the manuscript. **Done in code** (ACC-11).
- [ ] Reports in PDF and Word print the extraction notice and the confidence label. **Not done.** The app shows both.
- [ ] A process-level timeout behind the regular-expression fixes (SEC-1 backstop). **Not done.**
- [ ] Sign-in cookies sent only over HTTPS (SEC-20). **Owner action**; Streamlit offers no setting.

## 2. Operational readiness

- [x] Health endpoints: `/_stcore/health` for the app and `/health` for the webhook service. **Done in code.**
- [ ] An external uptime monitor on both. **Owner action** (section 13).
- [x] Optional error monitoring with Sentry, scrubbed of text, variables, headers and cookies. **Done in code**; `sentry_sdk` has not run here.
- [ ] A Sentry project and `SENTRY_DSN`, if monitoring is wanted. **Owner action.**
- [x] Structured logs that hold no manuscript text, file names or email addresses. **Done in code.**
- [ ] Backups: a weekly `pg_dump`, kept encrypted and outside the repository, and a restore tried once into a new database. **Owner action.** The commands are in `docs/DEPLOYMENT_GUIDE.md`, section 8.
- [ ] A support address in `CONTACT_EMAIL`, monitored daily. **Owner action.**
- [ ] A named person and a response time for support mail, and a short refund and complaint routine. **Not done.**
- [x] Reconciliation script, safe to run repeatedly, report-only by default; it skips purchases of deleted accounts that were credited, reports a payment refunded before its credit, and refuses SQLite in production. **Done in code** (ACC-8, ACC-4, ACC-5).
- [ ] Reconciliation scheduled weekly and after any webhook outage. **Owner action.**
- [x] Admin page with the funnel, revenue net of refunds for each currency, AI cost per 1,000 words, file types and feedback. **Done in code** (ACC-15).
- [ ] `ADMIN_EMAILS` set and the page checked with a second account. **Owner action.**
- [ ] A retention period for `events` and `finding_feedback`, and a pruning routine. **Not done.** Nothing deletes them automatically.
- [ ] Incident handling: who is told, and what is checked first, when (a) payments stop crediting, (b) OpenAI returns quota errors, (c) the database is unreachable, (d) a data breach is suspected. **Not done.** The code reports each condition; no written procedure exists. The ICO expects notification of a reportable breach within 72 hours.
- [ ] An OpenAI monthly budget and usage alerts. **Owner action** (section 5).
- [ ] Hosting terms checked for commercial use on Streamlit Community Cloud and on the webhook host, including region and DPA. **Owner action.**
- [ ] A staging deployment kept for test-mode checks before each release. **Owner action.**

## 3. Payment readiness

- [x] Stripe Checkout with one-off packs of 10,000 and 50,000 words. **Done in code.**
- [x] One idempotent credit path shared by the return from Stripe, "Refresh my balance", the webhook and reconciliation. **Done in code.**
- [x] Webhook with signature verification, replay tolerance of 300 s, a 512 KiB body limit, and events `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired` and `charge.refunded`. **Done in code**, checked against the Stripe SDK's signature code in development.
- [x] Refunds remove the unspent words of the pack, once, never below zero. **Done in code.**
- [x] A refund that arrives before the credit is kept (migration 5), and the payment is never credited afterwards. **Done in code** (ACC-4).
- [x] The return page says "We are confirming your payment" until a credit is verified. **Done in code** (ACC-10).
- [x] Stripe keys checked against the environment: live only in production, test only outside it. **Done in code.**
- [ ] Stripe account in the operator's legal name, with business details, support email and customer receipts set. **Owner action.**
- [ ] Prices decided. **Owner action.** `docs/UNIT_ECONOMICS.md` recommends £9 for 10,000 words and £29 for 50,000, VAT-inclusive; at those prices gross margin is 79% or more in every case modelled, before hosting, accountancy, refunds and disputes.
- [ ] Products, Price IDs and the `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE` variables set, in test mode and then live mode. **Owner action.**
- [ ] Webhook host deployed; endpoint added with the five events; `STRIPE_WEBHOOK_SECRET` set on the host and in the app. **Owner action.**
- [ ] A test-mode purchase, a repeated delivery, a closed-tab purchase, a cancellation, a full refund and a refund before credit, each checked. **Owner action.** **Blocks taking money.**
- [ ] One real purchase of the smallest pack, then refunded. **Owner action.**
- [ ] Disputes: handled by hand. **Not done in code.** Watch the Stripe dashboard.
- [ ] Partial-refund and refund-after-spending cases tried with a real Stripe refund. **Owner action.** Tested with fakes only.
- [ ] VAT: registration status, EU digital-services position, and whether to use Stripe Tax. **Owner action** with an accountant.
- [ ] Consent to immediate supply of digital content, and the loss of the 14-day right to cancel, collected at checkout. **Not done.** The checkout does not collect it; the terms need a policy first.
- [ ] A monthly or time-limited plan. **Not done**, and not planned for launch.

## 4. Legal readiness

- [x] Privacy notice and terms written from the app's actual behaviour: data held, processors, cookies, retention, deletion. **Done in code** (drafts).
- [x] A test that no unexpected placeholder or bracketed text remains, and a production start-up stop while any `[OWNER:` remains. **Done in code** (ACC-2).
- [ ] Every `[OWNER: ...]` placeholder replaced: legal name, address, company number, effective date, supervisory authority, refund policy, liability cap, governing law and courts. **Owner action** (section 9). **Blocks taking money**, and production does not start until it is done.
- [ ] `tests/test_legal_pages.py` changed to assert that no `[OWNER: ...]` text remains. **Owner action.**
- [ ] Both pages reviewed by a solicitor. **Owner action.**
- [ ] Refund policy and right-to-cancel wording decided. **Owner action.**
- [ ] Data processing agreements in place with OpenAI, Stripe, Google, the database host and the hosting provider; a zero-data-retention request to OpenAI considered. **Owner action.**
- [ ] The ICO data protection fee checked, and an EU representative considered if serving EU users from outside the EU. **Owner action.**
- [ ] A retention period for purchase records stated in the privacy notice. **Owner action.** The analytics notes cite HMRC's five-year and six-year periods; confirm which applies.
- [x] Account deletion in the app, with purchase records kept in pseudonymised form. **Done in code.**
- [x] No manuscript stored; the 15-minute in-memory copy at sign-in described in the notice. **Done in code.**
- [ ] Cookie position confirmed in a browser on the live site (no analytics cookie from Streamlit, no request to `data.streamlit.io`). **Owner action** (section 12).
- [ ] The Terms' statement that the operator claims no rights in manuscripts or rewrites confirmed as intended. **Owner action.**
- [ ] A decision on whether unused words expire. **Owner action.** They do not today, and are lost on account deletion.
