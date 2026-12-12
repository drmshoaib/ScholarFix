# QA test plan

This plan lists the tests ScholarFix needs before its first paying customers: what each covers, how it runs, and where it lives. It goes with docs/SECURITY_REVIEW.md, which holds the security findings (SEC-n). Defects found while writing the plan are numbered QA-n.

Each test is one of three kinds:

- **Automated**: runs in the pytest suite with no network and no credentials.
- **Mocks**: automated, with OpenAI, Crossref, Stripe or the database replaced by a fake.
- **Manual**: needs a person, a browser, or real test credentials (Google OAuth client, Stripe test keys, OpenAI key with credit, PostgreSQL). Run these on a staging deployment, never against production data.

## Running the suite

```
SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q
```

Set `TEST_DATABASE_URL` to a throwaway PostgreSQL database to run the 62 PostgreSQL variants of the ledger and webhook tests. GitHub Actions does this on every push (`.github/workflows/tests.yml`, PostgreSQL 16) and fails if any of them skips. It has run: the third run, at `e4cdcbf`, is green with all 62 PostgreSQL cases passing on PostgreSQL 16 (1004 passed, 1 skipped).

### Results, 12 December 2026

Branch `launch/phase1` at `e4cdcbf`, Python 3.12.2, Streamlit 1.57.0, macOS.

**942 passed, 63 skipped, 0 xfailed, 0 failed in 72 s.** The baseline before this work was 113 passed and 12 skipped. The 63 skips are 62 PostgreSQL variants (`TEST_DATABASE_URL` not set) and one LibreOffice round trip. On GitHub Actions (Ubuntu 24.04, Python 3.12, PostgreSQL 16) the same suite gives 1004 passed and 1 skipped, the LibreOffice round trip. The count at the earlier stages of the run is in docs/TEST_REPORT.md.

The plan was first written against an early branch (237 passed, 13 skipped, 37 xfailed). Since then every xfail has been retired as its finding was fixed (docs/SECURITY_REVIEW.md, "Fix pass"), QA-1 and QA-2 included, and the acceptance review's fixes added tests (docs/ACCEPTANCE_REVIEW.md).

Files named in this plan are below; every file is counted in docs/TEST_REPORT.md.

| File | Passed | Skipped | xfailed |
| --- | --- | --- | --- |
| tests/test_legal_pages.py | 28 | 0 | 0 |
| tests/test_security_auth_billing.py | 31 | 0 | 0 |
| tests/test_security_config.py | 7 | 0 | 0 |
| tests/test_security_logging.py | 7 | 0 | 0 |
| tests/test_security_redos.py | 25 | 0 | 0 |
| tests/test_security_rendering.py | 24 | 0 | 0 |
| tests/test_security_store.py | 16 | 0 | 0 |
| tests/test_security_third_parties.py | 29 | 0 | 0 |
| tests/test_security_uploads.py | 16 | 0 | 0 |
| tests/test_qa_documents.py | 49 | 0 | 0 |
| tests/test_qa_flows.py | 8 | 0 | 0 |
| tests/test_accounts_and_billing.py | 35 | 28 | 0 |
| tests/test_webhook_and_reconcile.py | 61 | 34 | 0 |

No strict xfail is left. The slowest file was tests/test_security_redos.py when the plan was written (about 14 s), because each of its 12 cases runs to a 1 s deadline.

## Functional tests

| ID | What is checked | Kind | Where |
| --- | --- | --- | --- |
| F-1 | PDF, Word and LaTeX files are read into text | Automated | test_parsers_optional.py, test_qa_documents.py |
| F-2 | The sample paper gives a report; Improve and Download steps open | Automated | test_qa_flows.py::test_sample_paper_report_improve_and_export, test_landing_page.py |
| F-3 | Numeric and author-year citations are matched with the reference list | Automated | test_citations_and_bibtex.py |
| F-4 | LaTeX citations are matched with a .bib file or `\bibitem` list | Automated | test_citations_and_bibtex.py |
| F-5 | References are verified against Crossref: confirmed, mismatched, missing, skipped | Mocks | test_reference_and_journal_checks.py, test_security_third_parties.py |
| F-6 | Live Crossref check of five real references, one with a wrong year | Manual | staging, no credentials needed |
| F-7 | Journal profiles flag limits, missing sections and style | Automated | test_reference_and_journal_checks.py |
| F-8 | Clarity findings: long sentences, repeated words, undefined acronyms, notation | Automated | test_feedback_and_reports.py, test_sections_and_rewrite.py |
| F-9 | Findings ordered by severity, with the verdict leading | Automated | test_feedback_and_reports.py, test_report_verdict.py |
| F-10 | PDF and Markdown reports are produced | Automated | test_parsers_optional.py, test_qa_documents.py |
| F-11 | Downloaded PDF and Markdown open correctly in a viewer | Manual | staging |
| F-12 | Sign in with Google and see the free trial balance | Manual | staging, Google OAuth test client |
| F-13 | The trial is granted once per account | Automated | test_accounts_and_billing.py |
| F-14 | Rewrite of a chosen section, with review and accept or reject per paragraph | Mocks | test_rewrite_and_docx.py, test_security_auth_billing.py |
| F-15 | Live rewrite of a short section with each tone and amount of change | Manual | staging, OpenAI key with credit |
| F-16 | Tracked-changes Word file records insertions and deletions | Automated | test_rewrite_and_docx.py |
| F-17 | The Word file opens in Microsoft Word and LibreOffice with revisions that can be accepted | Manual | desktop; never yet done (initial audit) |
| F-18 | Buy a word pack with a Stripe test card; balance rises once | Manual | staging, Stripe test keys |
| F-19 | Checkout records a pending session and settles it once | Mocks | test_accounts_and_billing.py |
| F-20 | Balance and history shown newest first | Automated | test_accounts_and_billing.py |
| F-21 | Account deletion removes data and pseudonymises purchases | Mocks | platform branch tests; check after merge |
| F-22 | Account deletion from the account menu, then sign in again | Manual | staging |
| F-23 | Manuscript survives sign-in (hand-over) | Mocks and manual | platform branch tests; staging |
| F-24 | Product events and finding feedback are recorded with no text | Mocks | platform branch tests; check after merge |
| F-25 | Admin page is refused to non-admin accounts | Manual | staging, after platform merge |
| F-26 | Legal pages, footer links and contact address | Automated | test_legal_pages.py |
| F-27 | New document clears the previous manuscript and rewrites | Automated | test_qa_flows.py, test_qa_documents.py |
| F-28 | Layout on a phone (375 px) and a tablet | Manual | staging, browser device emulation |

## Failure tests

| ID | Failure | Expected behaviour | Kind | Where |
| --- | --- | --- | --- | --- |
| E-1 | Database cannot be opened | Free checks still work; sign-in and rewrites say they are unavailable | Mocks | test_qa_flows.py::test_free_checks_still_work_when_the_database_is_down (**QA-2**, fixed) |
| E-2 | Database stops on staging during use | As E-1, with no traceback shown | Manual | staging, stop PostgreSQL |
| E-3 | OpenAI key missing | Rewrite fails with a message; no words charged | Automated | test_qa_flows.py::test_rewrite_with_openai_unavailable_charges_nothing |
| E-4 | OpenAI fails for some passages | Failed paragraphs left as written and not charged | Mocks | test_rewrite_and_docx.py, test_security_auth_billing.py::test_failed_passages_are_not_charged |
| E-5 | OpenAI returns an error or empty text | `RewriteError`, message shown | Mocks | test_sections_and_rewrite.py::test_rewrite_failure_raises |
| E-6 | OpenAI quota exhausted (HTTP 429) on staging | Message shown, nothing charged | Manual | staging, key with no credit |
| E-7 | Crossref unreachable or erroring | Lookups reported as not checked; order kept; no crash | Mocks | test_reference_and_journal_checks.py::test_verify_references_keeps_order_and_survives_network_errors |
| E-8 | Crossref rate limit (HTTP 429) | Back off and report not checked | Mocks | test_security_third_parties.py (SEC-5, fixed) |
| E-9 | Empty or text-free files (empty .tex, whitespace, comment only, empty Word, blank PDF) | Polite message, no exception | Automated | test_qa_documents.py::test_documents_without_text_are_refused_with_a_message |
| E-10 | Invalid files (empty or garbage PDF and Word, renamed types, unknown extension) | "We could not read" message | Automated | test_qa_documents.py::test_unreadable_files_give_a_message_not_an_exception |
| E-11 | Malformed LaTeX (unbalanced braces, unclosed environments and maths, stray `\end`, preamble only, 5,000-deep nesting, unclosed verbatim, recursive macros, control characters) | Report or message, no exception | Automated | test_qa_documents.py::test_malformed_latex_is_checked_or_refused_cleanly |
| E-12 | Broken .bib entries | Good entries still read | Automated | test_qa_documents.py::test_bib_file_with_broken_entries_is_read_without_error |
| E-13 | Unusual encodings (Latin-1, UTF-16, BOM, CRLF, old Mac CR, right-to-left and emoji, CJK, combining marks, invalid UTF-8) | Checks and all four exports work | Automated | test_qa_documents.py::test_unusual_encodings_go_through_checks_and_exports |
| E-14 | Very large text: 600,000-character Word thesis | Read and checked in under 30 s (measured 1.3 s) | Automated | test_qa_documents.py::test_a_long_thesis_in_word_is_read_and_checked |
| E-15 | 1 MB of realistic prose through every check | Under 10 s (measured about 0.9 s) | Automated | test_security_redos.py |
| E-16 | Hostile large files (zip bomb, 3,000-page PDF, flate bomb, 6 MB .tex) | Refused quickly with a message | Automated | test_security_uploads.py (SEC-2, fixed) |
| E-17 | Control characters in a section or file name | Word export still produced | Automated | test_qa_documents.py (**QA-1**, fixed) |
| E-18 | Payment cancelled | "You have not been charged"; no words added | Automated | test_qa_flows.py::test_cancelled_payment_is_reported_and_credits_nothing |
| E-19 | Return link opened twice, or by another account | Credited once, to the buyer only | Mocks | test_security_auth_billing.py, test_accounts_and_billing.py |
| E-20 | Duplicate Stripe webhook events | Credited once | Mocks | test_accounts_and_billing.py::test_concurrent_credits_with_one_ref_apply_once; platform webhook tests after merge |
| E-21 | Duplicate and out-of-order webhooks on staging (`stripe events resend`, `stripe trigger`) | Credited once; wrong signature refused | Manual | staging, Stripe CLI and test keys |
| E-22 | Buyer closes the tab after paying | Credited by the webhook, or at next sign-in | Mocks and manual | test_accounts_and_billing.py; staging |
| E-23 | Delayed payment method completes later | Credited when it clears | Mocks | test_security_auth_billing.py (SEC-16, fixed) |
| E-24 | Not enough words for the chosen section | Warning, no OpenAI call, no charge | Mocks | test_security_auth_billing.py::test_rewrite_is_refused_without_enough_words |
| E-25 | Two tabs rewrite at once on one balance | Total charge equals words rewritten; second refused if short | Mocks | test_security_auth_billing.py (SEC-3, fixed) |
| E-26 | Session expiry: close the tab, wait over 2 minutes, reopen | Landing page; manuscript gone; balance unchanged | Manual | staging |
| E-27 | Sign-in hand-over expires (wait 16 minutes at the Google page) | Signed in; asked to upload again | Mocks and manual | platform branch tests; staging |
| E-28 | Network drops during a rewrite and returns within 2 minutes | Session resumes; charged once; result shown | Manual | staging, disable the network |
| E-29 | Network drops during a rewrite for over 2 minutes | Session lost; check whether words were charged for a result never shown, and record the outcome | Manual | staging |
| E-30 | Sign-in cookie expired or signed with an old secret | Treated as signed out, no error | Manual | staging, rotate `cookie_secret` |

## Security tests

The automated security tests are listed by finding in docs/SECURITY_REVIEW.md. In brief:

| Area | Kind | Where |
| --- | --- | --- |
| Slow regular expressions (12 cases) and a realistic 1 MB control | Automated | test_security_redos.py |
| Zip bomb, XML external entities, entity expansion, page and text limits, oversized LaTeX, `\input`, upload limit, no temporary files | Automated | test_security_uploads.py |
| HTML escaping in findings, panels, previews, diffs, report, rewrite review and export; Markdown injection; path traversal in `?page=`; PDF links; Word XML | Automated | test_security_rendering.py |
| SQL injection through every store method; statement text never contains user values; wildcard probes | Automated | test_security_store.py |
| Sign-in required for rewrites; development words; verified email; rewrite charging; Stripe replay, return URLs, session id format, delayed payments; output budget | Mocks | test_security_auth_billing.py |
| What reaches Crossref and OpenAI; host allow-list; concurrency | Mocks | test_security_third_parties.py |
| No manuscript text or file names in logs; secrets hidden from `repr` | Automated | test_security_logging.py |
| XSRF and CORS on; error details; usage statistics; development sign-in in the example file; no keys in tracked files; ignored secret files | Automated | test_security_config.py |
| Cookies on the live site and no request to `data.streamlit.io` | Manual | browser developer tools (owner item 10 in the review) |
| A slow upload in one browser does not stall another browser | Manual | staging, two browsers, after SEC-1 |
| `pip-audit` against the pinned requirements | Manual | before each release (SEC-19) |
| Production refuses development mode, a placeholder `cookie_secret` and missing settings | Mocks and manual | platform branch tests; staging start-up |

## Acceptance tests before launch

Run on staging with test credentials, then repeat A-1, A-2 and A-8 on production with a real low-value purchase that is then refunded.

- **A-1.** A visitor with no account checks the sample paper and a real 30-page PDF. The report appears without error. Target, to be confirmed by the owner: under 30 s for the PDF.
- **A-2.** Sign in with Google, receive the trial once, rewrite one section, accept some paragraphs and reject others, and download the Word file. It opens in Microsoft Word with the accepted changes as tracked revisions.
- **A-3.** Buy the smallest pack with a Stripe test card. The balance rises once. Repeat, closing the tab before returning: the webhook credits it. Resend the event: no second credit.
- **A-4.** Cancel a checkout: no words added, cancellation message shown.
- **A-5.** Delete the account. Data is gone, the purchase row keeps no email, and signing in again does not grant a second trial (after SEC-11).
- **A-6.** Every high finding (SEC-1 to SEC-4) is fixed: its xfail markers are removed and the tests pass. Done: no xfail is left.
- **A-7.** The legal pages show no `[OWNER: ...]` text. Production now refuses to start while any remains (ACC-2). When the owner fills the placeholders, change the tests in tests/test_legal_pages.py that assert they are present, as a launch reminder, to assert that none remain.
- **A-8.** In the browser, only the cookies listed in the privacy notice are set, and no request goes to `data.streamlit.io` (after SEC-7).
- **A-9.** With the database stopped, no traceback is shown and the free checks work (SEC-8 and QA-2 are fixed).
- **A-10.** Each hostile file from test_security_uploads.py, uploaded through the browser, is refused within 2 s with a message (SEC-2 is fixed; the acceptance review did this at 0.3 s or less).

## Defects found

QA-1 and QA-2 are fixed; their tests pass. The descriptions are kept as written.

**QA-1. Word export fails on control characters in titles.** reports/docx_generator.py:52 passes the title to `document.add_heading` without removing control characters, so a section name or file name containing `\x0c`, `\x00` or `\x0b` raises `ValueError` and the download step fails. The body text is already cleaned by `_run`. Fix: apply the same cleaning to the title. Owner: rewriting workstream. Test: tests/test_qa_documents.py::test_word_export_accepts_control_characters_in_titles (xfail, three cases). The PDF and Markdown exports handle the same titles (passing test).

**QA-2. A database outage stops every page.** `account_store()` is opened on every run, so when the database cannot be opened the whole app fails, including the free checks, and Streamlit shows the error (see SEC-8). Fix: catch the store error (the platform branch adds `DatabaseUnavailable`), show sign-in and rewrites as unavailable, and keep the checks working. Owner: platform and UX. Test: tests/test_qa_flows.py::test_free_checks_still_work_when_the_database_is_down (xfail). Check again after the platform merge.

**Performance.** reports/pdf_generator.py embeds the 1.3 MB, 1024 x 1024 logo in every PDF, so each report is about 1.5 MB and takes about 1 s to build. The download step in app.py builds the PDF and Word files on every rerun, before the visitor asks for them. A 200 px logo and building files on request would cut both. tests/test_qa_documents.py points the report at an empty assets folder to keep the suite fast.

## Gaps

- The PostgreSQL tests (62 cases) run only with `TEST_DATABASE_URL`. CI runs them on PostgreSQL 16; run them against the production database version too before launch.
- Google sign-in, live OpenAI rewrites and Stripe payments are manual, because they need credentials.
- The Word output has never been opened in Microsoft Word (F-17).
- Run the whole suite again after any change to the money path, and check that the CI run stays green.
