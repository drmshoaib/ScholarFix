# Acceptance review

Independent QA review of branch `launch/phase1` at commit `4c21a8c`, 12 December 2026. The reviewer did not write any of the code. No tracked file was changed.

Method, in brief:

- I ran the full suite and read the payment, ledger, rewrite and hand-over code line by line.
- I drove `app.py` through Streamlit's `AppTest` on three synthetic manuscripts built for this review, and on hostile and malformed files.
- I ran the real app in a browser at 1280 px and 375 px wide.
- I probed the webhook, reconciliation, refund and reservation code with scratch scripts against throwaway SQLite databases.
- A second agent mutated the money-path tests in memory to see whether they would catch a broken implementation.

No call was made to OpenAI, Stripe or Crossref. In every scratch driver, sockets to any host other than localhost raised an error. OpenAI and Stripe were replaced by fakes, and a fake `stripe` module was placed in `sys.modules`. `.env` was not read; the relevant variables were set to empty before start-up, so `load_dotenv` could not fill them. All scratch files and databases were kept in a `mktemp -d` directory outside the repository.

Suite: `SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q` gives **855 passed, 26 skipped in 56.5 s**. That matches the last recorded result. The skips are 25 PostgreSQL variants (no `TEST_DATABASE_URL`) and one LibreOffice round trip.

## 1. Verdict

ScholarFix is ready for a free beta, used signed out. It is not yet ready to take money. The free report was reliable on the manuscripts I built: a LaTeX paper, a Word paper and a two-column PDF. Every finding was a seeded error, with no false positive, and every hostile file was refused with a clear message within 0.3 s. The payment core holds. Credits come only from Stripe data read on the server, and exactly once per Checkout Session in every race I ran on SQLite.

Three issues block a paid launch:

- **ACC-1.** The rewrite validator accepts a dropped minus sign and swapped numbers. This breaks the brief's rule that results and numbers are never changed.
- **ACC-2.** The legal pages still carry `[OWNER: ...]` placeholders, and nothing stops them reaching production.
- **ACC-3.** The PostgreSQL ledger, which production must use, has never been run (since run in CI: see Status).

Of the six medium issues, ACC-4 and ACC-5 concern money and should be fixed before launch.

| Severity | Count | Issues | Fixed |
| --- | --- | --- | --- |
| Critical | 0 | | |
| High | 3 | ACC-1 to ACC-3 | ACC-2 and ACC-3; ACC-1 in part |
| Medium | 6 | ACC-4 to ACC-9 | All six |
| Low | 7 | ACC-10 to ACC-16 | All seven |

## After the fix pass

Each issue below now has a "Status" line, written by the agent that fixed it; the reviewer's findings are unchanged. The fixes were merged as `ea72793`. Fifteen issues are fixed and one (ACC-1) is partly fixed. The branch was pushed on 12 December 2026 and is not merged into `main`. At `e4cdcbf` the suite gives 942 passed and 63 skipped locally (62 PostgreSQL cases and one LibreOffice case), and 1004 passed and 1 skipped on GitHub Actions, run 48956803480, where the PostgreSQL cases ran; the numbers in this review are those of `4c21a8c`.

- **ACC-1** is partly fixed. The validator now rejects changed signs, comparisons, same-unit order and dropped repeats. Numbers of different units may still move past each other.
- **ACC-3** is fixed. `.github/workflows/tests.yml` runs the suite against PostgreSQL 16, and a READ COMMITTED isolation fault in the PostgreSQL path is corrected. All 62 PostgreSQL cases passed on a real PostgreSQL 16 server in CI. They have not run against the production provider (Neon or Supabase), which is an optional owner check.

Before taking money, four things remain, and only the owner can do them:

1. Merge `launch/phase1` into `main`.
2. Fill in the `[OWNER: ...]` placeholders in the legal pages. Production now refuses to start until they are gone.
3. Make a Stripe test-mode purchase end to end: the return, the webhook, a closed-tab purchase, a refund and a refund before credit.
4. Run the OpenAI quality check on a funded account: real rewrites of real papers, the rejection rate and the cost per 1,000 words.

On PostgreSQL 15 and later the database role also needs `CREATE` on schema `public`. The steps are in `docs/MANUAL_ACTIONS_REQUIRED.md`.

## 2. Answers

### Can a new researcher understand the product?

Yes. In the browser, the landing page states the purpose in one sentence. It offers the sample paper with no account, and three example cards open real findings from that sample. "How it works", "Pricing", "Questions" and the privacy notice answer the obvious questions: storage, who sees the text, and how words are counted.

The report opens with a verdict ("1 thing to fix before you submit, and 4 more worth a look"). Each finding ends with a plain "What to do" line.

Two things detract. The landing page promises "references you never cite", which is not checked for author-year papers (ACC-6). On a phone, the top bar of the workspace overlaps (ACC-12).

### Can they upload a valid manuscript?

Yes, in all three formats. Uploaded through `AppTest`:

- **LaTeX, 547 words.** natbib, siunitx, amsmath, a `\newcommand` macro, two appendices, and keys and names such as Müller, Łukasiewicz, Núñez and Ó Briain.
- **Word, 614 words.** Numeric citations including the range `[4–6]`, two OMML equations, a table, Greek letters, units, and an appendix after the reference list.
- **Two-column PDF, 472 words.** Built with reportlab, with author-year citations.

All three loaded with extraction quality "good" and no exception. The PDF columns came out in reading order, and the PDF was counted as one two-column page.

Edge cases, each handled in 0.3 s or less with no exception:

| File | Result |
| --- | --- |
| Empty PDF, empty Word file, random bytes, corrupt zip | "We could not open ..." |
| Empty .tex | "We found no text ..." |
| LaTeX renamed to .pdf | Refused as unreadable |
| Upper-case `.TEX` extension | Accepted |
| 26 MB file | Refused by the upload limit |
| 5.9 MB .tex | Refused by the text limit |
| 199 KB Word zip bomb (200 MB inside) | Refused by the unpacked-size limit |
| 20,000-deep braces, recursive macros, unclosed `equation` and `$`, a stray `\end`, control characters | Loaded |
| `\input` of files not uploaded | Loaded, with a notice naming the missing files |
| Latin-1 .tex | Decoded with its accents |

The suite covers the same ground in tests/test_security_uploads.py and tests/test_qa_documents.py. One message has awkward wording (ACC-16).

### Can they get a reliable report?

Largely yes. The seeded errors found were:

- **LaTeX:** the cited key `tanaka2016`, missing from the .bib file; the dangling `\ref{fig:residuals}`; and the uncited `unused2010`, reported as a summary line.
- **Word:** duplicate references [3] and [12]; uncited [12] and [13].
- **PDF:** Smith (2019), which has no reference-list entry.

There was no false positive in any of the three. The bundled sample gives its five intended findings.

Missed:

- The uncited Zhou (2015) in the author-year PDF. The check does not exist for author-year citations (ACC-6).
- The undefined acronyms ADCP (LaTeX) and SE and CI (Word). These are used once, and the acronym check needs more than one use, by design.

Real journal PDFs remain the largest untested risk, as the roadmap says.

### Can they understand and correct the findings?

Yes. Each finding carries:

- a severity group and a title;
- detail naming the exact keys or numbers, for example "These entries have the same DOI or the same text: [3] and [12]";
- the quoted sentence and its section, where one applies;
- a "What to do" line;
- a confidence note when confidence is lower ("Probably right; check before changing anything");
- "Useful" and "Not right" buttons.

"What we checked" lists which checks ran and which did not, and "See the text we read" shows the extracted text. The PDF and Word reports do not yet print the confidence label or the extraction notice (listed as left open in docs/work/G-final-integration.md).

### Can they register and sign in?

This cannot be verified offline. The code:

- uses `st.login` (OIDC);
- refuses `email_verified: false` (accounts/identity.py:43);
- refuses a weak `cookie_secret` in production (config.py:284-291);
- grants the trial once per email through `trial_grants` (accounts/store.py:324-351).

Tests: test_security_auth_billing.py::test_unverified_email_is_not_accepted, test_handover_and_app_platform.py::test_production_refuses_a_placeholder_cookie_secret and ::test_a_deleted_account_gets_no_second_trial.

I used development sign-in only. The trial was granted once, and the account menu, history and deletion worked. Every sign-in flow in the suite also runs in development mode.

### Can they buy word credits securely?

Yes, on the evidence available. Card details stay on Stripe Checkout (billing/stripe_gateway.py:176-194).

With a fake `stripe` module, I drove the real `app.py`:

- the buy button read "10,000 words for 9.00 GBP", and a pending checkout was recorded;
- returning before payment credited nothing;
- returning after payment credited 10,000 words once;
- replaying the same return link credited nothing more;
- a made-up `cs_test_` id credited nothing and was never looked up.

Other safeguards checked:

- A session id from another account is never sent to Stripe (billing/service.py:232-235). In my probe the attacker gained 0 words and no lookup was made.
- A key from the wrong mode is refused (stripe_gateway.py:127-149).
- Live-mode events are ignored outside production (billing/webhook.py:120-124).

One message is misleading (ACC-10). Real Stripe test mode was not available.

### Are credits allocated exactly once?

Yes, within one SQLite database. The ledger credit has the UNIQUE reference `stripe:<session id>`. It is written in the same transaction that marks the purchase credited (accounts/store.py:566-614; accounts/migrations.py:65).

My probes:

- **Concurrency.** 20 trials, each with nine concurrent callers: three webhooks, three polls and three reconciliations. Every call had to return without an exception. The balance was exactly 10,000 every time.
- **Out-of-order events.** Async success, then completed-but-unpaid, then async failure, then expiry. The purchase stayed credited and the balance stayed at 10,000 (`PURCHASE_RANK`, store.py:52).
- **Bad signatures.** Missing, stale, wrong-secret, garbage and `v0`-only signatures all got 400 and wrote nothing.

Tests: test_webhook_and_reconcile.py::test_paid_checkout_is_credited_once_however_often_it_arrives, ::test_events_out_of_order_cannot_undo_a_credit and ::test_forged_and_malformed_requests_are_refused_before_the_database. When the review agent disabled the UNIQUE-reference check, 18 tests failed.

Exceptions:

- a payment refunded before it was credited is credited later (ACC-4);
- the webhook can credit into a different database from the app (ACC-5);
- none of this has run on PostgreSQL (ACC-3; since run in CI: see Status).

### Can they rewrite academic prose?

Yes, with a fake OpenAI client. Signed in, with the Word paper and "Whole document" chosen:

- 11 passages were sent;
- 402 words were reserved, 337 charged and 65 returned;
- one passage was rejected for a changed number and not charged;
- the tracked-changes and revised-text downloads appeared.

Failure paths:

- **OpenAI unavailable (no key).** Shown in the browser and in `AppTest`: "Rewriting is temporarily unavailable. No words have been used." The ledger shows the reservation and its release, and the balance is unchanged.
- **Not enough words.** With 50 words left and a 66-word part, the rewrite was refused before any call.

Concurrency: in 10 trials, 10 threads each tried to reserve 300 of 1,000 words. Exactly three succeeded every time, and releasing the same reservation twice credited once.

The quality of live rewrites was not verified. Passages that come back unchanged are still charged (ACC-13).

### Are citations, equations and numerical results preserved?

Mostly, not always. In my probes `check_rewrite` (feedback/rewrite.py:503-535) **rejected**:

- a changed `\cite` key or `\ref`;
- a changed `\SI` unit, and m changed to km;
- κ changed to λ;
- changed inline mathematics;
- an added numbered citation, and "et al." added to an author-year citation;
- a result changed from 0.41 to 0.14 (in the full app run);
- a dropped Unicode minus sign.

It **accepted**:

- a dropped ASCII minus sign (-0.42 became 0.42), both in the probe and in the full app run, where the passage was charged;
- two numbers swapped (12 and 31 m3/s);
- `p <` and `p >` swapped when both appear in the paragraph;
- one of two repeated "5"s dropped;
- "increased" changed to "decreased";
- "significant" changed to "not significant";
- an added, unsupported claim.

The first four are deterministic and fixable (ACC-1). The semantic changes need the author. The review step says so ("A rewrite can shift meaning: check numbers, claims and technical terms"), but the Improve step tells LaTeX users that changed numbers are caught.

Word equations travel as `[equation]` markers. The export shows the markers, not the equations, as documented in docs/work/G-final-integration.md.

### Can they export a valid corrected document?

Structurally yes, but the file has not been opened in Word. In the tracked-changes file from the app run:

- each change is a `w:ins` and `w:del` pair with author "ScholarFix", an ISO date and a unique id;
- deleted text sits only in `w:delText`;
- accepting every change gives the rewrite, and rejecting every change gives the original. I rebuilt both texts from the XML.

Tests: test_rewrite_exports.py::test_changes_are_revisions_with_author_date_and_unique_ids and ::test_accepting_or_rejecting_every_change_gives_rewrite_or_original. Report PDFs and Markdown files were built for all three papers.

The LibreOffice round trip is skipped here (not installed), and the file has never been opened in Microsoft Word (QA F-17). The Word file holds only the rewritten section, as text without its equations.

### Is unpublished manuscript content handled securely?

Yes, with small gaps.

- **Database.** Analytics events and feedback rows held only counts and fixed labels. A row from my run: `report_ok {"file_type":"sample","findings":5,...}`. Ledger reasons hold counts only.
- **Network.** With the app open in the browser, every request went to `localhost:8796`, and none to `data.streamlit.io`. An `ajs_anonymous_id` cookie left by another localhost app did not return once cleared, so SEC-7 holds.
- **Hand-over.** I checked the mechanism in a real browser with a scratch page that uses the app's own `handover` module. The cookie was set by the `st.html` script and read by a new session through `st.context.cookies`. The document was claimed once, and the cookie was then cleared.
- **Third parties.** Crossref receives only reference text (SEC-21 tests). OpenAI receives the chosen passages and no email address.

Gaps: findings that quote the manuscript stay in session memory after "New document" (ACC-11), and the Sentry fallback (ACC-14).

### Can the application recover from common service failures?

Yes, on every user-facing path I tested.

- **Database unavailable.** I pointed the ledger at a path that cannot be created. Landing, upload, report and export all worked. The account menu and the Improve step said the account could not be reached. There was no exception.
- **OpenAI unavailable.** The user sees a message and nothing is charged.
- **Crossref unavailable.** The suite covers this with mocks (test_reference_and_journal_checks.py::test_verify_references_keeps_order_and_survives_network_errors; the message is at app.py:146). My own UI attempt failed on a driver error, so I have not seen it myself.
- **Webhook with the database down.** It returns 503, so Stripe retries (test_webhook_and_reconcile.py::test_database_outage_asks_stripe_to_retry).

Session expiry was not tested in a browser. From the code:

- a rewrite that stops part-way returns every reserved word (`finally` in `run_rewrite`, app.py:2042-2044);
- a release held back by a database outage lives only in session state (app.py:1966-1968). If the session ends first, those words stay reserved and need a correction by hand. The docstring at app.py:1985-1989 says so.

### Can the owner deploy the application using the documentation?

Probably, with care. docs/DEPLOYMENT_GUIDE.md covers, in order: local set-up, the database, Community Cloud, the webhook host, Stripe in test mode and then live mode, monitoring, health checks, backups, a smoke test and rollback.

I checked that the webhook service imports with Streamlit, OpenAI, PyMuPDF, pylatexenc, reportlab, python-docx and the Stripe SDK all blocked. requirements-webhook.txt is therefore enough, as the guide says.

Gaps:

- In production, the webhook service starts without `DATABASE_URL` and reports itself healthy, and the smoke test would not notice (ACC-5).
- Removing the legal placeholders relies on the owner remembering (ACC-2).

I did not follow the guide on a real host. Another agent edited DEPLOYMENT_GUIDE.md during this review; I read the version on disk at about 02:00 UTC.

## 3. Launch requirements

| Requirement | Status | Evidence and notes |
| --- | --- | --- |
| Authentication | Requires external credentials or manual verification | Verified email, cookie-secret and trial rules tested with mocks; only development sign-in was exercised |
| Account deletion | Implemented and tested with mocks | Real SQLite plus AppTest in development mode (test_account_can_be_deleted_after_confirmation); purchases kept under `deleted:<hash>` (my probe); sign-out after deletion and Google sign-in again not verified |
| Manuscript hand-over | Requires external credentials or manual verification | Store tested; cookie set, read, claimed once and cleared in a real browser (this review); the `st.login` redirect and the 0.8 s settle time not verified |
| Database and migrations | Requires external credentials or manual verification | SQLite verified; PostgreSQL never executed (ACC-3; since run in CI: see Status) |
| Stripe Checkout | Implemented and tested with mocks | The full return path driven with a fake `stripe` module (this review); no real test-mode purchase |
| Webhook | Implemented and tested with mocks | Signature scheme, idempotency, ordering and mode filter verified with locally signed events; production configuration gap (ACC-5) |
| Reconciliation | Implemented and tested with mocks | Credits once alongside the other two paths; misreports deleted accounts (ACC-8) and credits refunded payments (ACC-4) |
| Refunds | Implemented and tested with mocks | Full, partial and repeated refunds tested; refund before credit lost (ACC-4); disputes not handled (documented) |
| Test/live separation | Implemented and verified | Key-mode refusals and the `livemode` filter run in probes and tests; real keys not available |
| OpenAI limits and costs | Implemented and tested with mocks | Timeout, retries, quota handling, output budget, cost per request; no per-account limit on uncharged attempts (ACC-7) |
| Rewrite validation | Incomplete | Deterministic checks work for citations, labels, units, Greek and LaTeX; accept sign loss and reordered numbers (ACC-1) |
| Prompt-injection handling | Implemented and tested with mocks | System message, random-tag delimiters, output cap; validation catches only changed protected tokens, so injected prose that keeps them is accepted |
| Word tracked changes | Requires external credentials or manual verification | XML structure, revision ids and accept-all and reject-all text verified; never opened in Word or LibreOffice |
| Extraction quality | Implemented and verified | Quality metrics and notices; two-column synthetic PDF read in order; real journal PDFs not tried |
| Citation styles | Incomplete | Numeric, LaTeX `\cite` with .bib or `\bibitem`, and author-year missing-entry checks verified; no uncited check for author-year (ACC-6) |
| Integrity checks | Implemented and verified | Dangling labels, duplicate references and uncited numeric references found in this review's papers; retraction status relies on Crossref and is tested with mocks |
| Journal profiles | Implemented and verified | Three generic profiles plus custom limits (assets/journal_profiles.json); no named journals yet |
| Analytics | Implemented and verified | Events written with counts and fixed labels only (database dump from the browser session) |
| Finding feedback | Implemented and verified | Browser click recorded one row and showed in the admin table |
| Admin dashboard | Implemented and verified | Rendered in the browser for an address in `ADMIN_EMAILS` (SQLite); revenue ignores refunds (ACC-15) |
| Configuration validation | Implemented and verified | App stops in production with named problems (tests); the webhook service does not (ACC-5) |
| Error monitoring | Implemented and tested with mocks | `sentry_sdk` not installed; scrubber tested; fallback weakens one setting (ACC-14) |
| Legal pages | Incomplete | `[OWNER: ...]` placeholders remain and are not refused in production (ACC-2) |
| Upload limits | Implemented and verified | 26 MB, a zip bomb, 5.9 MB of LaTeX and malformed files all refused or handled within 0.3 s |
| Demo | Implemented and verified | Sample paper, example cards and the example Word download, in the browser |
| Accessibility and mobile | Implemented and verified | No horizontal overflow at 375 px; colour-contrast tests pass; the top bar overlaps on phones (ACC-12); screen readers not tried |
| Deployment documentation | Requires external credentials or manual verification | Complete and ordered; not followed on a real host |

## 4. Issues found

### ACC-1 (High): the rewrite validator accepts a dropped minus sign and reordered numbers

**Evidence.** In the full app run with a fake model, "changed by -0.6 points" was rewritten as "changed by 0.6 points". The paragraph passed validation, was charged 31 words, and was offered as a rewrite.

The probe of `check_rewrite` also accepted:

- "-0.42" changed to "0.42";
- "rose from 12 m3/s in winter to 31 m3/s in summer" changed to "from 31 ... to 12";
- "(p < 0.05) ... (p > 0.2)" with the two signs swapped;
- one of two repeated "5"s dropped.

The causes are in feedback/rewrite.py:

- `_NUMBER_RE` (lines 367-370) has no sign;
- numbers are compared as a set (lines 487 and 527), so order and multiplicity are ignored;
- symbols are also compared as a set (lines 484 and 523).

This breaks the brief's rule on results and numbers. It also contradicts the Improve step, which tells LaTeX users that "a paragraph whose citations, numbers, equations or labels would change is kept as written" (app.py:2316-2318). Word and PDF users are not shown that note at all, although their rewrites are checked too.

**Fix.**

- Capture an optional sign in `_NUMBER_RE`: hyphen-minus, U+2212, or an en dash after a space or bracket.
- Compare numbers as an ordered list within each sentence, or at least as a `Counter`.
- Bind each comparison operator to the number after it (`<0.05`).
- Add one test per accepted case above.
- Show the validation note for every format, and word it to match what is checked.

**Status:** Partly fixed in 4a7a8c6. `check_rewrite` now rejects a changed or dropped sign, a changed comparison, swapped values of the same unit and a dropped repeat, with one test per probe case in tests/test_rewrite_validation.py. Numbers of different units may still move past each other, because the existing test that allows "In 2020 the flow was 5 m/s" requires it. The validation note for Word and PDF users is not changed: it is outside `run_rewrite`.

### ACC-2 (High): the legal pages still hold owner placeholders, and production does not refuse them

**Evidence.** assets/legal/privacy.md lines 32, 34 and 138, and assets/legal/terms.md lines 24, 26, 36, 58, 78 and 86, hold `[OWNER: ...]`. That covers the operator's legal name, address and company number, the effective date, the refund policy, the liability cap, the governing law and the supervisory authority. In the browser, `?page=privacy` showed "ScholarFix is run by [OWNER: operator legal name]".

`config.validate` does not look at the legal pages, and tests/test_legal_pages.py asserts that the placeholders are present (QA plan, A-7). A paid service whose terms say "[OWNER: refund policy]" does not give consumers the trader and cancellation information they are owed.

**Fix.** The owner fills in every placeholder and has the pages reviewed. In code, add a critical production `Problem` when any `[OWNER:` remains in assets/legal/*.md, and change the test to assert that none remain.

**Status:** Fixed in c80aaa4. `config.legal_placeholder_problems` is a critical start-up problem in production while any `[OWNER:` remains in assets/legal/*.md, and a warning in development (tests/test_legal_pages.py). The owner still fills in the pages (manual actions, section 9).

### ACC-3 (High): the PostgreSQL ledger has never been executed

**Evidence.** All 25 PostgreSQL variants skip, and psycopg is not installed here. accounts/migrations.py:15 says the PostgreSQL statements "have been reviewed but not yet run against a real server". Nothing has ever run:

- the advisory lock (accounts/store.py:187-200);
- the rewriting of `?` to `%s` (store.py:183-185);
- `rowcount` after `ON CONFLICT DO NOTHING`;
- the READ COMMITTED reasoning in `set_purchase_status`.

The three-path race test has no PostgreSQL variant. Under SQLite, `BEGIN IMMEDIATE` locks the whole file, so the tests cannot detect a wrong per-account lock key. Production must use PostgreSQL (config.py:223-229).

**Fix.** Before launch:

- run the full suite with `TEST_DATABASE_URL` set to a disposable Neon branch on the production server version;
- parametrise tests/test_webhook_and_reconcile.py over both backends;
- run `scripts/init_db.py --check`, then apply, then open `?page=admin` against that database.

**Status:** Fixed in 95724ad and e4cdcbf. .github/workflows/tests.yml runs the suite with a postgres:16 service and fails if the PostgreSQL cases skip; the webhook tests, the three-path race and new refund races are parametrised over both backends. The review found one dialect bug, fixed in 95724ad: the locks relied on READ COMMITTED without setting it. The branch was pushed on 12 December 2026. The first CI run failed on an apt source (4fb90e7) and the second on unpinned dependencies (e4cdcbf pinned them). The third, run 48956803480 at e4cdcbf, is green: 1004 passed, 1 skipped, with all 62 PostgreSQL cases run on PostgreSQL 16. They have not run against the production provider (Neon or Supabase); that remains an optional owner check.

### ACC-4 (Medium): a refund made before the credit is lost, and the payment is credited later

**Evidence.** A probe reproduced it. A checkout was started, its `checkout.session.completed` webhook never arrived, and the payment was fully refunded. The `charge.refunded` webhook got 200 "unknown payment", because `record_refund` finds no credited purchase (accounts/store.py:690-698). `reconcile_payments --apply` then credited 10,000 words, because a Checkout Session's `payment_status` stays "paid" after a refund and `reconcile_checkouts` credits any paid session (billing/service.py:275-281). Stripe's own retry of a `checkout.session.completed` that once got 503 would do the same, and so would the buyer's return link.

This order is likely in practice. A customer writes "I paid but have no words", the owner refunds, and the weekly reconciliation that the guide recommends credits the words.

**Fix.** Choose one:

- Record unmatched refunds by PaymentIntent, and have `credit_purchase` skip (or immediately debit) a session whose PaymentIntent was refunded.
- In reconciliation, retrieve the PaymentIntent's latest charge and skip refunded ones.

As a minimum, answer an unmatched refund with 500, so that Stripe keeps retrying it until the credit exists.

**Status:** Fixed in e9604e8. Migration 5 keeps a refund that matches no credited purchase in `refunds_before_credit`, and `credit_purchase` applies it in the credit's transaction, so a late webhook, the return and reconciliation add no words (tests in tests/test_webhook_and_reconcile.py and tests/test_accounts_and_billing.py).

### ACC-5 (Medium): in production, the webhook service runs on a local SQLite file when `DATABASE_URL` is missing

**Evidence.** I started it with `APP_ENV=production`, a signing secret and no `DATABASE_URL`. It only logged a warning (webhook_app.py:119-130). `/health` returned `{"status": "ok", "database": "ok", "configured": true}`. A signed live `checkout.session.completed` was answered 200 "credited", but into the SQLite file at `SCHOLARFIX_DB_PATH` (webhook_app.py:46-61), which the app never reads.

Stripe will not retry a 200. The deployment guide's smoke test, step 5, would pass, because the buyer's return credits the payment in the app's database. Buyers who do not come back wait for the next reconciliation, and on hosts that wipe their disk the record is lost.

**Fix.** In `_startup`, exit when `APP_ENV=production` and either `DATABASE_URL` or `STRIPE_WEBHOOK_SECRET` is empty. Report the backend (`"postgresql"` or `"sqlite"`) in `/health`, and add that check to the smoke test.

**Status:** Fixed in 0069f95. `webhook_app._startup` exits in production without `DATABASE_URL` or `STRIPE_WEBHOOK_SECRET` (shared check `config.webhook_problems`), the store factory answers 503 rather than open SQLite, `/health` reports the backend, and the reconciliation script refuses SQLite in production.

### ACC-6 (Medium): uncited references are never checked for author-year manuscripts

**Evidence.** `_check_author_year` (feedback/citation_checker.py:537-564) matches citations to entries in one direction only. Calling `analyse_citations` directly on a four-entry list with an uncited Zhou (2015) gave no issue, and so did the two-column PDF. The report's "What we checked" says only "Author-year citations: 8 distinct, 10 occurrences". It does not say that uncited references were not checked, while the landing page promises "references you never cite" (app.py:945 and 1197). Author-year is the usual style in the social sciences and much of the natural sciences, so many users get false reassurance.

**Fix.** Match each reference entry's first surname and year against the cited pairs, and report entries that nobody cites at medium confidence. Add a summary line "Reference list: N entries". Until that exists, say in "What we checked" that uncited references are checked only for numeric and LaTeX citations.

**Status:** Fixed in b974bfc. `_check_uncited_author_year` reports entries whose first author and year match no citation; tests/test_uncited_author_year.py covers 16 cases, including Gödel, Ł and Á.

### ACC-7 (Medium): failed and rejected rewrites are free, with no limit per account

**Evidence.**

- When no passage passes, `run_rewrite` returns every reserved word (app.py:2107-2126).
- Each rejected passage costs two OpenAI requests (feedback/rewrite.py:590-627).
- The only rate limit in the app is `REFERENCE_CHECKS_PER_HOUR` (a search for rate, throttle and daily limits found nothing else).

The reservation needs only enough balance, so a free-trial account can press "Suggest a rewrite" without end on text built to be rejected. One way is to ask the model to begin with "Here is the rewritten text:", which the artefact check rejects. It costs the account nothing and the operator about $0.05 a press on gpt-4o. docs/UNIT_ECONOMICS.md (line 45) assumes at most 15% of passages are rejected twice.

**Fix.**

- Limit rewrite requests per account (for example 30 an hour and 200 a day).
- Limit uncharged token spend per account per day.
- After a few consecutive requests in which every passage was rejected, charge a small minimum.
- The owner sets a monthly budget in the OpenAI project.

**Status:** Fixed in 33e911c. `run_rewrite` refuses a request once the account has had `UNCHARGED_REWRITES_PER_HOUR` (default 10) requests in the past hour that charged nothing, counted from the usage table, so a reload does not reset it (tests/test_rewrite_charging.py). No daily token cap or minimum charge was added; the OpenAI budget stays a manual action.

### ACC-8 (Medium): reconciliation misreports purchases made by accounts later deleted

**Evidence.** In a probe, a purchase was credited by the webhook and the account was then deleted.

- The dry run reported "credit 10,000 words".
- `--apply` reported `deleted_account`, logged "belongs to a deleted account; refund it" and exited 1.

The same happens on every run whose period covers the purchase. `delete_account` removes the ledger credit (accounts/store.py:477-483), and `reconcile_checkouts` decides from `is_credited`, which reads the ledger (billing/service.py:276-278). The tool used for money therefore tells the owner to refund a purchase that was delivered and possibly spent.

**Fix.** Treat a purchase whose status is `credited` as done, whatever the ledger holds. Reword the log message so that it no longer advises a refund for credited purchases.

**Status:** Fixed in 1121172. Reconciliation skips any purchase marked credited, a late webhook for it is a duplicate, and only a never-credited payment of a deleted account is reported, with a log line that says so (tests/test_webhook_and_reconcile.py).

### ACC-9 (Medium): the money-path tests are weaker than their names

**Evidence.** I confirmed each by reading the test. The review agent's in-memory mutations confirmed the first three.

- **The return from Stripe is untested.** No test drives `?checkout=success` through `sync_account` or `refresh_balance`. test_qa_flows.py:80 runs with no gateway, so "credits nothing" is guaranteed by configuration.
- **The overlapping-rewrites test is too lenient.** test_security_auth_billing.py:147 (test_overlapping_rewrites_cannot_exceed_the_balance) asserts only `sum(rewritten) == charged`. It passes when both tabs are refused (0 == 0).
- **The three-path race test hides crashes.** test_webhook_and_reconcile.py:440 does not require all nine calls to return. An exception in a thread only raises a pytest warning, so the test passes when polling and reconciliation both crash.
- **The settlement tests never consult the gateway.** test_accounts_and_billing.py:342 (test_settle_ignores_unknown_plan) and the replay calls in test_security_auth_billing.py:339 stop at the pending list.

**Fix.**

- Add an `AppTest` of the return path with a fake `stripe` module, as this review did.
- Assert `rewritten == [600]` and that the second tab saw a warning.
- Assert `len(results) == 9`, and turn `PytestUnhandledThreadExceptionWarning` into an error.
- Give the settlement tests an email with a pending checkout, and assert on the gateway's lookups.

**Status:** Fixed in 93c2b8b, with the race test in 95724ad. tests/test_qa_flows.py drives `?checkout=success` and `?checkout=cancelled` through a fake `stripe` module; the overlapping-rewrites test asserts `rewritten == [600]` and the warning; the race requires nine results and no thread exception; the settlement tests assert the gateway's lookups.

### ACC-10 (Low): "Your payment has been received" appears when nothing was verified

**Evidence.** Driving the app with the fake `stripe` module, the same green message appeared after returning before payment, after replaying a used link and after a made-up session id: "Thank you. Your payment has been received. If the words are not in your balance yet ..." (app.py:754-760). No words were added in any of these cases, so this is a message problem only. It will still mislead buyers whose payment is pending and produce support requests.

**Fix.** Say "received" only when words were credited or the session is paid. Otherwise say that confirmation has not arrived yet, and how to refresh.

**Status:** Fixed in cfcc2df. With nothing credited the return page says "We are confirming your payment"; test_return_from_stripe_does_not_claim_a_payment_that_was_not_verified.

### ACC-11 (Low): "New document" leaves the previous findings in session memory

**Evidence.** After uploading the Word paper and pressing "New document", `raw_text` was empty but the two findings and the citation summary remained. `reset_document` (app.py:481-488) clears only the file name, the text and the source document. It leaves findings with their quoted sentences, reference results, `rewrite_items` and the journal requirements. The privacy notice says the text is discarded when the user starts a new document.

**Fix.** Clear every key derived from the document in `reset_document`: findings, citation summary, reference results, the .bib file, rewrite items and choices, finding feedback and journal requirements.

**Status:** Fixed in cfcc2df. `reset_document` clears every document-derived key; test_new_document_clears_everything_derived_from_the_manuscript checks the keys and the quoted text.

### ACC-12 (Low): on a phone, "New document" covers the ScholarFix name

**Evidence.** In the browser at 375 x 812, the workspace top bar draws the "New document" button over "ScholarFix". The cause is in assets/style.css: the brand column may shrink to nothing (`min-width: 0`, `nowrap`, lines 616-625), while the buttons keep their natural width (lines 747-751).

**Fix.** Below about 420 px, hide the brand text and keep the mark, or let the top bar wrap to two lines. Add the workspace at 375 px to the manual QA list.

**Status:** Fixed in bc25fdd. Below 420 px the workspace top bar wraps, with the name on its own line; checked at 375 px in the browser, and test_workspace_top_bar_wraps_on_a_phone.

### ACC-13 (Low): passages returned unchanged are charged

**Evidence.** `words_charged` is set for every candidate that passes validation, including one identical to the original (feedback/rewrite.py:622-625). In the app run, 337 words were charged while the changed paragraphs held 131 words. The FAQ says words are counted "in the paragraphs that are rewritten" (app.py:1278), and the Improve step says "A rewrite uses one word for each word it rewrites" (app.py:2305). A real model in "Light" mode may return clean paragraphs unchanged.

**Fix.** Charge only items whose rewrite differs (`item.changed`), or say in the FAQ and the pricing text that unchanged paragraphs are charged.

**Status:** Fixed in 899e65b. A passage returned unchanged is charged nothing and is reported as needing no changes (tests/test_rewrite_charging.py, tests/test_rewrite_recovery.py).

### ACC-14 (Low): the Sentry fallback drops `include_local_variables=False`

**Evidence.** analytics/monitoring.py:108-110. The fallback for older SDK versions keeps only `dsn`, `environment`, `send_default_pii`, `before_send` and `before_breadcrumb`. Local variables, which can hold manuscript text, would then be protected only by the `before_send` scrubber. The security review raised this under "Other observations", and it is still open.

**Fix.** Add `include_local_variables` to the essential settings, or leave monitoring off if the SDK rejects it.

**Status:** Fixed in f849bf3. The fallback keeps `include_local_variables=False`, and an SDK that rejects it is not started (tests/test_analytics_and_admin.py).

### ACC-15 (Low): the admin revenue figure ignores refunds and assumes two-decimal currencies

**Evidence.** admin/metrics.py:145 sums `amount_total` over credited purchases without subtracting `refunded_amount`. `_money` in admin/page.py divides every currency by 100.

**Fix.** Subtract the refunded amounts, show the refunds as their own figure, and format the amount by currency.

**Status:** Fixed in 0f96549. The admin table shows revenue, refunds made in the period and net for each currency, formatted by `format_amount`, which knows Stripe's zero-decimal currencies (tests/test_analytics_and_admin.py).

### ACC-16 (Low): awkward wording when a file is over the text limit

**Evidence.** A 5.9 MB .tex file gave "long.tex holds more text, more than we can check in one go". When no word count is known, `upload_problem` puts "more text" into the sentence (app.py:317-322).

**Fix.** When `detail` is 0, say "long.tex is longer than we can check in one go."

**Status:** Fixed in 256f3aa. With no word count the message reads "long.tex is longer than we can check in one go."; test_over_limit_message_without_a_word_count_reads_plainly.

## 5. What I could not verify, and why

- **Google sign-in.** No OAuth client or network. This includes the hand-over across a real `st.login` redirect, with its 0.8 s wait for the cookie script, and the cookies' flags on the live site.
- **Stripe test mode.** No keys or network. Real Checkout, webhook deliveries and retries, `livemode` flags, delayed payment methods, refunds and disputes in the dashboard, and restricted keys were all out of reach.
- **PostgreSQL.** No server, and psycopg is not installed (ACC-3; since run in CI: see Status).
- **OpenAI.** No calls allowed. Real rewrite quality, how often rewrites are rejected, live 429 and quota behaviour, and the cost figures in UNIT_ECONOMICS.md were not checked.
- **Crossref.** No calls allowed. Live lookups and retraction notices were not checked, and my own attempt to press "Verify references" with the network blocked failed on a driver error, so that path rests on the suite's mocks.
- **Microsoft Word and LibreOffice.** Neither is available here. The tracked-changes file was checked as XML only.
- **Streamlit Community Cloud.** Copying secrets into the environment, the single process the hand-over relies on, the session time-out and app sleeping all need the host.
- **Session expiry in a real browser.** QA plan items E-26, E-28 and E-29 were not run.
- **Real journal PDFs and scanned PDFs.** Only synthetic PDFs and the suite's fixtures were used.
- **Screen readers and keyboard-only use.** Not tried; only the contrast tests and a visual check at 375 px.
- **`pip-audit`, Sentry delivery, and load across several server processes.** These tools and set-ups were not available.
