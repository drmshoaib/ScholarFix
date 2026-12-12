# ScholarFix roadmap

12 December 2026

This replaces the roadmap of 11 December 2026. The product, audience and phase structure are unchanged. What has changed is that phase 1 is built: the work the old roadmap listed, and the ten blocking issues in `docs/INITIAL_AUDIT.md`, now have code answers. What remains of phase 1 is the owner's setup of accounts and the legal pages.

## The end product

ScholarFix is a pre-submission check for academic manuscripts. A researcher uploads a draft paper or thesis chapter before it goes to a journal or an examiner, and gets a report of what reviewers and editors notice first: broken citations, wrong or missing references, exceeded journal limits and prose that is hard to read. It then helps fix them, with every change tracked.

| Aspect | Position |
| --- | --- |
| Users | PhD students, early-career researchers, authors writing in a second language |
| Buyers | Individuals first; graduate schools and research offices later |
| Revenue | Checks free; rewrites paid by the word in one-off packs; institutional licences later |
| Difference | Reference and citation integrity, native LaTeX, tracked changes, no stored manuscripts |

General writing tools such as Grammarly, Writefull, Paperpal and Trinka focus on language. ScholarFix checks whether the manuscript holds together.

## Where it stands

The product is still ahead of the evidence. It is now built to be sold: no real customer has used it, and none of the outside services (Stripe, Google sign-in, OpenAI) has run against the code, and PostgreSQL has run only in CI on version 16, not on the production provider. The automated suite has 942 passing tests and 63 skipped locally (62 need a PostgreSQL database and one needs LibreOffice), against 113 and 12 at the start of the work. On GitHub Actions it gives 1004 passed and 1 skipped, with the PostgreSQL cases run. An independent acceptance review of the finished branch found sixteen issues; fifteen are fixed and one is partly fixed (`docs/ACCEPTANCE_REVIEW.md`).

Built since the last roadmap, and covered by tests:

- **Platform.** Versioned database migrations, purchase records, a Stripe webhook in its own small app, reconciliation, refund handling, one idempotent credit path, start-up checks of the configuration, optional error monitoring, account deletion, an in-memory hand-over that keeps the manuscript across sign-in, and an admin page of usage figures.
- **Manuscripts.** Two-column PDF reading with a good, fair or poor rating of each extraction; numeric, superscript and author-year citations; integrity checks for figures, tables, equations, LaTeX labels, DOIs, duplicate references, reference formatting and spelling; retracted references through Crossref; softer findings when the text was read badly.
- **Rewriting.** Client timeouts, retries and quota handling; a guard against instructions hidden in a manuscript; a check that each rewrite keeps citations, numbers, equations and links; words reserved before the call and released after; a tracked-changes Word file.
- **Experience.** Clear severity labels, locations, a list of what was checked, specific upload errors, feedback buttons on each finding, accessibility fixes.
- **Security.** Twenty-one findings reviewed; sixteen fixed, three partly fixed, one accepted and one left for the owner (`docs/SECURITY_REVIEW.md`).

Not yet verified: real sign-in, real Stripe payments, PostgreSQL in production, OpenAI rewrites on a funded account, PDF extraction on real journal papers, and the Word file opened in Word.

## Roadmap at a glance

| Phase | When | Focus | State |
| --- | --- | --- | --- |
| 1. Launch properly | 2 to 4 weeks | Secrets, Stripe, legal pages, OpenAI credits | Technically complete; owner actions remain |
| 2. Prove demand | 2 to 3 months | 30 to 50 real users; measure use and payment | Next commercial priority; measurable through the admin page |
| Decision | End of phase 2 | Do users pay and come back? If not, change the offer before building more | |
| 3. Deepen checks | Months 3 to 6 | What reviewers flag, with few false positives | Part built; see below |
| 4. Change shape | Months 6 to 12 | Saved projects, integrations, teams | Unchanged |

## Phase 1: launch properly

State: technically complete. The code for every item the old roadmap listed has been written and tested. What remains is the owner's account setup and decisions; the full list, in order, is `docs/MANUAL_ACTIONS_REQUIRED.md`.

Done in code:

- [x] Configuration in environment variables, with a start-up check that stops production on unsafe settings
- [x] Price IDs read from `STRIPE_PRICE_PACK_SMALL` and `STRIPE_PRICE_PACK_LARGE`, not from `assets/billing_plans.json`
- [x] Draft privacy notice and terms written from the app's behaviour
- [x] `CONTACT_EMAIL` supported
- [x] Error monitoring (optional Sentry) and usage counts that store no manuscript text
- [x] The manuscript held across sign-in, in memory, for 15 minutes, once
- [x] A webhook, reconciliation and refunds

Owner actions still open:

- [x] Merge `launch/phase1` into `main` (done on 12 December 2026 as PR #1, merge commit `e33df15`; CI green on `main`)
- [ ] PostgreSQL host, `DATABASE_URL`, `python scripts/init_db.py`
- [ ] Google OAuth client and the `[auth]` secrets
- [ ] Stripe products, Price IDs, webhook host and endpoint, signing secret; one full test-mode purchase and refund, then live mode and one real purchase
- [ ] OpenAI credit and a choice of model
- [ ] `APP_ENV=production`, `APP_BASE_URL`, `ANALYTICS_SALT`, `ADMIN_EMAILS`, `CONTACT_EMAIL`, `CROSSREF_MAILTO`
- [ ] Fill in the `[OWNER: ...]` placeholders and have the legal pages reviewed
- [ ] Open the tracked-changes file in Word
- [ ] Optionally run the 62 PostgreSQL tests against a throwaway database on the production provider's version (CI runs them on PostgreSQL 16)
- [ ] Run `pip-audit`; check the cookies on the live site

Phase 1 is finished when a stranger can sign in, buy a pack, rewrite a section and download the Word file without help, and you have seen the payment arrive through the webhook.

## Phase 2: prove people want it (2 to 3 months)

This is the next commercial priority, and the decision point is unchanged. The goal is evidence that researchers find the report useful and will pay for rewrites. Recruit 30 to 50 real users from your own network: PhD students, colleagues and co-authors.

The old roadmap asked for measures that did not exist. Most now do, on the admin page (`?page=admin`, open only to `ADMIN_EMAILS`), for 7, 30 or 90 days or all time:

| Measure | Where it appears | Note |
| --- | --- | --- |
| Uploads that reach a report | Checks and conversion: upload to report | Counts `upload` and `report_ok` events |
| Whether files are read correctly | Extraction failures by file type | Failures are shown per file type, not per document |
| Findings marked useful | Finding usefulness by category | "Useful" and "Not right" buttons on each finding |
| Users who try a rewrite | Checks and conversion: report to rewrite attempt | |
| Users who buy a word pack | Attempt to purchase; purchases and revenue | Counted per signed-in user |
| Users who come back | Users: returning | Defined as seen on a later day than the account was created. This is weaker than "returns with a second manuscript" |
| Cost of a rewrite | Rewrites and AI cost: cost per 1,000 words | Replaces the assumed figures in `docs/UNIT_ECONOMICS.md` |

Signed-out visitors are counted by a random id for each visit, so the funnel before sign-in is a count of visits, not people.

What to do alongside:

- Read the "Reading the file" findings and the rewrites that were kept unrewritten. The largest technical risk is still PDF extraction. Test real two-column journal PDFs early and steer users to Word or LaTeX where the rating is fair or poor.
- Note each time a user asks for a check you do not have; it sets the order of phase 3.
- Decide in advance what counts as success (the share of users who try a rewrite, the share of those who buy a pack, and how many return), so the decision is not made after seeing the figures. The thresholds are yours to set.

At the end of the phase, decide. If almost nobody pays or returns, change the offer before building more checks.

## Phase 3: deepen the checks (months 3 to 6)

The goal is unchanged: catch more of what a reviewer would flag, while keeping false positives low. Each check should be judged by its false-positive rate on real manuscripts, not by the number of checks. The order should follow what users in phase 2 ask for most.

Built, and to be judged on real manuscripts (to date only on invented fixtures):

- Figures, tables and equations that are cited but missing, numbered out of order or never cited
- LaTeX labels that are undefined or defined twice
- Reference entries formatted inconsistently (low severity, needs a clear majority)
- Malformed DOIs and duplicate references
- Cited papers that have been retracted, from Crossref

Not done:

- Numbers in the abstract that disagree with the results. It was not built: abstract numbers are routinely rounded, converted or derived, and no rule was found that separates real inconsistencies from these at a useful false-positive rate.
- Notation and terms used inconsistently across sections. Only the earlier notation hint exists.
- Ready-made profiles for the 20 or so journals the first users submit to. There are three typical profiles (research article, short communication, review).
- The reports (PDF and Word) showing each finding's confidence and the extraction notice. The app shows both; the downloaded reports do not.
- A process-level timeout behind the regular-expression fixes, and measurement of PDF streams that are not FlateDecode (SEC-1 and SEC-2 limits).
- A daily cap on new free trials across the service (SEC-11).
- Handling for payment disputes.
- A lock file for dependencies, and a regular `pip-audit`.

## Phase 4: change the product's shape (months 6 to 12)

This phase goes ahead only if phase 2 shows demand. It moves ScholarFix from a one-off check to a tool people keep using.

- Optional saved projects with encrypted storage, so a manuscript survives sign-in and versions can be compared
- An Overleaf or Word integration, because that is where people write
- Team and institutional plans for graduate schools and research groups
- A move from Streamlit to a standard web front end and a custom domain

Streamlit's limits show here. The hand-over keeps a manuscript across sign-in only while one server process runs and for 15 minutes; a custom domain needs extra work, pages are hard for search engines to index, and the hosting branding stays.

## Risks and the next move

| Risk | Effect | Response |
| --- | --- | --- |
| Poor PDF text | False findings lose trust quickly | Findings are softened and the file is rated; test real PDFs in phase 2; steer users to Word or LaTeX |
| Few people pay | No income to fund phases 3 and 4 | Decide at the end of phase 2; try institutional pilots |
| Rewrite cost and quality | Margins and trust depend on the OpenAI model | Each rewrite's cost is now recorded; review sample rewrites; choose the model on pass rate as well as price |
| Rewrites rejected too often | Customers get unrewritten paragraphs and little value | Read the failure reasons in phase 2; loosen or tighten checks on evidence |
| Privacy concerns | Researchers will not upload unpublished work | Files stay unstored; legal pages describe the behaviour; get them reviewed |
| An untried integration fails | A payment or sign-in problem on day one costs trust | Run the full test-mode sequence on staging before going live |
| Free trial abuse | Cost without income | One trial per email now; add a cap if the admin page shows abuse |

The next move is to finish the owner actions in phase 1, then real users. More features before that would build further ahead of the evidence.
