# Security and privacy review

Workstream E (security, privacy and QA), December 2026. Reviewed at commit 8d99a82 of `main`, with read-only checks of the uncommitted platform, manuscripts and rewriting worktrees where a finding touches their changes.

The review found no critical issue. Four findings are high: an anonymous visitor can stall the whole server with a small LaTeX file (SEC-1) or exhaust its memory with a compressed upload (SEC-2); overlapping rewrites can spend more words than an account holds (SEC-3); and the example environment file turns on development sign-in (SEC-4). The database layer, the HTML escaping and the Stripe settlement held up under every test.

Each finding that code can show has a strict `xfail` test. When the fix lands the test passes, pytest reports it as a failure (XPASS strict), and the marker should then be removed. Run the suite with:

```
SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q
```

Result on this branch: 237 passed, 13 skipped, 37 xfailed in 33 s (baseline 113 passed, 12 skipped). The extra skip is the macro-expansion test, which waits for the manuscripts merge.

## Summary of findings

| ID | Severity | Area | Status | Evidence |
| --- | --- | --- | --- | --- |
| SEC-1 | High | Slow regular expressions stall every session | Fixed (ac8dd49) | All 12 hostile inputs finish in under 0.06 s, and in under 2 s at 3 MB; xfails removed and a 1 MB growth test added. No process-worker backstop |
| SEC-2 | High | No size, page or text limits on uploads | Fixed (ab3c190) | Word archive, PDF page, page-content, text, LaTeX source and macro limits in config.py (parsers/limits.py); the five SEC-2 tests pass and the app explains each refusal |
| SEC-3 | High | Overlapping rewrites overspend the balance | Fixed (e2fceb1) | Words reserved under the account lock before the call, unused words released once; test_overlapping_rewrites_cannot_exceed_the_balance passes |
| SEC-4 | High | `.env.example` turns on development sign-in | Fixed (e29b52c) | `.env.example` sets `false`; DEV_MODE also needs a localhost `APP_BASE_URL`; test_dev_mode_works_only_on_a_localhost_address |
| SEC-5 | Medium | Crossref calls exceed the public pool limit | Fixed (69ba05b) | Process-wide slots (1 public, 3 polite), paced requests, 429 back-off and five runs per session an hour; the SEC-5 test passes. No result cache, by design; `CROSSREF_MAILTO` still to set |
| SEC-6 | Medium | Rewrite charge does not follow OpenAI cost | Fixed (c964b4b) | `words_to_charge` is the larger of words and characters / 10; output budget follows the passage; both SEC-6 tests pass |
| SEC-7 | Medium | Streamlit usage statistics and cookie | Fixed (e29b52c) | `[browser] gatherUsageStats = false`; browser check on the live site still due (owner item 10) |
| SEC-8 | Medium | Error details shown to visitors | Fixed (e29b52c) | `[client] showErrorDetails = "none"`; database outages handled since the platform merge (QA-2) |
| SEC-9 | Medium | Unverified email accepted as the account | Fixed (platform merge; xfail retired in b45c7df) | `email_from_identity` refuses `email_verified` false |
| SEC-10 | Medium | Weak or placeholder `cookie_secret` not refused | Fixed (e29b52c) | Production start-up stops on a placeholder or a secret under 32 characters, without showing it |
| SEC-11 | Medium | Free trial can be claimed repeatedly | Partly fixed (2c81009) | `trial_grants` keeps the salted hash through deletion; a new Google account still gets a trial and there is no daily cap |
| SEC-12 | Low | Markdown injection through file names and .bib keys | Fixed (4c13564) | `md_text` escapes file names, .bib keys and emails; the SEC-12 test passes |
| SEC-13 | Low | Uploaded file names written to the log | Fixed (UX merge; xfail retired in b45c7df) | The log records the suffix and the exception type only |
| SEC-14 | Low | LaTeX headings kept in the word ledger | Fixed (rewriting merge; xfail retired in b45c7df) | Ledger reasons are "Rewrite (N words)" and "Rewrite: N unused words returned" |
| SEC-15 | Low | Checkout session id from the URL not validated | Fixed (c7e81a3) | Only `cs_(test\|live)_` ids of the account's own pending checkouts are looked up |
| SEC-16 | Low | Delayed payments dropped; no refund handling | Partly fixed (b45c7df, 1330314) | Delayed payments wait and are credited (platform merge); `charge.refunded` removes unspent words; disputes not handled |
| SEC-17 | Low | Prompt injection from manuscript text | Fixed (rewriting merge; verified) | System message, random-tag markers, validation of every rewrite and an output cap; three tests named in the Fix pass |
| SEC-18 | Low | Markdown report does not escape content | Accepted | Unchanged; the file is not rendered by the app |
| SEC-19 | Medium | Unpinned dependencies; audit not yet run | Partly fixed | Every dependency is pinned exactly to the tested version in requirements.txt, requirements-webhook.txt and pyproject.toml (e4cdcbf), and a test requires exact pins; no lock file for transitive packages, and pip-audit has not been run |
| SEC-20 | Low | Sign-in cookies lack the Secure flag | Open (owner) | No code change possible; serve over HTTPS only and confirm on the live site |
| SEC-21 | Low | Text after the reference list sent to Crossref | Fixed (bba4ba7) | The list ends at back matter or the first block that is not a reference, and each entry is cut to 600 characters; the SEC-21 test and nine new cases pass |

The review itself changed no code. The fixes came later, in the workstream merges and in the
fix pass described below. QA-1 and QA-2 are in docs/QA_TEST_PLAN.md; both are fixed.

Severity follows the effect on a paying launch. High means one visitor, with no special access, can deny the service to everyone or take paid work without paying. Medium means a real exposure that needs a precondition or that costs money slowly. Low means a limited leak or a correctness issue with a small blast radius.

## Fix pass

On 12 December 2026, on branch `launch/phase1`, the suite was repaired after the workstream
merges and the findings outside the manuscripts workstream were fixed, test first where no
test existed. Commits: b45c7df (suite repair; xfails retired for SEC-9, SEC-13, SEC-14,
SEC-16 delayed payments, QA-1 and QA-2), e2fceb1 (SEC-3), c964b4b (SEC-6), e29b52c (SEC-4,
SEC-7, SEC-8, SEC-10), 2c81009 (SEC-11), c7e81a3 (SEC-15), 1330314 (SEC-16 refunds) and
4c13564 (SEC-12).

Result: 615 passed, 27 skipped, 18 xfailed, against 36 failed, 515 passed, 20 skipped and 31
xfailed before. The remaining xfails belong to SEC-1, SEC-2, SEC-5 and SEC-21. The new skips
are PostgreSQL variants, which need `TEST_DATABASE_URL`.

SEC-17 needed no change: tests/test_rewrite_validation.py::test_prompt_keeps_passage_out_of_the_instructions,
::test_prompt_markers_cannot_be_guessed_by_the_manuscript and
tests/test_rewrite_recovery.py::test_model_that_obeys_an_injected_instruction_is_rejected
cover the merged design. Migrations 3 (`trial_grants`) and 4 (refund columns on `purchases`)
are new, and the Stripe endpoint needs `charge.refunded` added. docs/work/F-security-fixes.md
records the decisions, the nine test expectations that changed and why, and the owner's
remaining steps.

### Second fix pass: SEC-1, SEC-2, SEC-5 and SEC-21

Also on 12 December 2026, on `launch/phase1`, after the manuscripts merge. Commits: ac8dd49
(SEC-1), bba4ba7 (SEC-21), 69ba05b (SEC-5) and ab3c190 (SEC-2). Every strict xfail is now
retired. Result: 855 passed, 26 skipped (25 PostgreSQL variants, one LibreOffice check), 0
xfailed, against 5 failed, 770 passed, 26 skipped and 16 xfailed before the pass.

- SEC-1. The two cases the manuscripts merge had already fixed (narrative citations,
  repeated words) were passing; the other ten were rewritten with bounded or possessive
  scans, `str.find` for delimiters, one-pass brace matching in `parse_bibtex` and one-pass
  acronym collection. Each pattern was compared with the old one on random inputs; the only
  differences are nested `\[` or `\(` openers in rewrite planning and `@type(` entries that
  contain a line starting with `@`.
- SEC-2. Limits: 1,000 PDF pages, 2,000,000 characters of text, 100 MB unpacked for a Word
  file (at most 1,000 parts; any part over 10 MB packed beyond 100 to 1 is refused from its
  declared size), 10 MB of drawing instructions per PDF page (FlateDecode streams), 5 MB of
  LaTeX or .bib source and 5,000,000 characters after LaTeX macros. The review's 1 MB
  threshold for the ratio check refused a legitimate 4,000-paragraph Word thesis, hence
  10 MB.
- SEC-5. Results are not cached between sessions, because the privacy notice says nothing
  from a manuscript outlives its session. The per-session run limit can be reset by opening
  a new session; the process-wide pacing still holds the total to Crossref's limits.
- SEC-21. Back-matter headings recognised: appendix, supplementary material,
  acknowledgements, notes, funding, conflicts of interest, data availability, abbreviations,
  figure and table captions, and author biographies.

docs/work/G-final-integration.md has the details.

## Method

- Read every Python module, the Streamlit configuration, the example environment and secrets files, the legal pages and the tests. Read the installed Streamlit 1.57.0 source for the sign-in cookies, the upload manager, usage statistics and error display.
- Measured each regular expression and parser on adversarial input in-process, using `SIGALRM` to stop runaway matches. Python's `re` keeps the GIL for a whole match: a background thread that should have run about 284 times in 2.84 s ran once.
- Built hostile files in memory: a DOCX zip bomb, external-entity and entity-expansion DOCX files, a 20,000-page PDF, a PDF flate bomb, oversized and deeply nested LaTeX.
- Sent SQL injection payloads through every `AccountStore` method and recorded the statement text.
- Rendered the app in Streamlit's `AppTest` with markup in every user-controlled field and inspected each `st.html` body, the PDF link annotations and the Word XML.
- Scanned all 12 commits for provider key formats (OpenAI, Stripe live and restricted keys, webhook secrets, Google API keys and OAuth client secrets, private keys, database URLs with passwords). Only a fake placeholder was found, in tests/test_accounts_and_billing.py:195. No real secret is committed. `.env`, `.streamlit/secrets.toml`, `*.db` and `firebase_key.json` are ignored.
- Read the providers' own pages on data use and limits (see Sources).

No OpenAI or Stripe call was made, and no manuscript content was sent anywhere. Crossref and OpenAI were replaced by recorders in every test.

## Data lifecycle

1. **Upload.** `st.file_uploader` (app.py:750 and 995) accepts up to 25 MB (`.streamlit/config.toml`, `maxUploadSize = 25`). Streamlit's `MemoryUploadedFileManager` keeps the bytes in memory. The type is chosen by extension in parsers/__init__.py:9.
2. **Extraction.** python-docx, PyMuPDF and pylatexenc run in the Streamlit script thread of the visitor's session. No temporary file is written (tested). LaTeX `\input` and `\include` are read as text, never as files (tested).
3. **Session memory.** The raw text, the text used for checks, findings and rewrites live in `st.session_state`. They go when the visitor presses New document, or when Streamlit drops the session about 120 s after the tab disconnects (`server.disconnectedSessionTTL`). Nothing about the manuscript is cached across sessions.
4. **Sign-in hand-over** (platform branch, not merged). Pressing Sign in keeps the uploaded bytes in process memory for up to 15 minutes under a 32-byte random token, carried by the `scholarfix_handover` cookie; the new session claims it once. The design is sound. Total storage is capped at 200 MB, oldest first, so repeated large sign-ins can evict another visitor's stash; that only means re-uploading.
5. **Checks.** Regular-expression checks run in-process (SEC-1). They make no network calls.
6. **Crossref.** On request only. Each reference sends its DOI, or the first 400 characters of the entry, to `api.crossref.org`, with `doi.org` as a fallback; up to 50 references, two at a time (feedback/reference_checker.py:320, 342-363). The User-Agent names the app and `CROSSREF_MAILTO`.
7. **OpenAI.** On request, for a signed-in visitor with enough words. Passages of up to 1,500 characters, at most 20,000 characters per request (app.py:69), four at a time (feedback/rewrite.py:127). No email address or user identifier is sent.
8. **Exports.** The PDF report, Markdown report, clean PDF and tracked-changes Word file are built in memory for `st.download_button`. Text is escaped in the PDF (no `/URI` annotations from markup) and in the Word XML (tested).
9. **What persists.** The word ledger (email, change, reason, reference, date) and pending checkouts. After the platform merge: account rows, purchase records, usage records, and pseudonymous events and finding feedback with no text. None of these holds manuscript text; SEC-14, which kept LaTeX headings in the ledger, is fixed.
10. **Session end.** Session state is dropped. The hand-over entry expires after 15 minutes if not claimed.

## Findings

### SEC-1 (High): slow regular expressions stall every session

Several patterns backtrack catastrophically or rescan the text for every unmatched opener. Because `re` keeps the GIL, one slow match freezes every session on the server, including health checks. A 12 KB upload takes over 8 s; 20 KB takes over 30 s; the 25 MB limit allows far more.

| Pattern | Location | Input in the test | Measured |
| --- | --- | --- | --- |
| `_NARRATIVE_RE` | feedback/citation_checker.py:54-57 (with `_NAME` at :46) | `"A" * 12_000` | 10k: 8.1 s; 20k: over 30 s |
| `_CITE_RE` | bibtex/bib_matcher.py:23-25 | `"\\" + "cite" * 7_500` | 20 KB: 5.8 to 13.2 s |
| `MATH_PATTERN` | feedback/math_checker.py:7-11 | `"\\(" * 30_000`, `"a(" * 90_000`, `"\\begin{equation}" * 8_000` | 40 KB `\(`: 14.1 s; `a(` 1.35 s; `equation` 1.7 s |
| `_LATEX_OPTIONAL_ARG_RE` | feedback/citation_checker.py:33 | `"\\a[" * 70_000` | 40 KB: 0.7 s, quadratic |
| `parse_bibtex` | bibtex/bib_matcher.py:212-236 | `"@a{x,\n" * 5_000` | 20 KB: 6.9 s; 40 KB: over 30 s |
| `acronym_finding` | feedback/findings.py:187-213 | 60,000 distinct acronyms | 80 KB: over 30 s |
| `repeated_word_finding` | feedback/findings.py:166-184 (`_location` at :99) | 100,000 repeated pairs | 71 KB: 6.7 s |
| `_LATEX_ABSTRACT_RE` | utils/sections.py:97 | `"\\begin{abstract}" * 8_000` | 80 KB: 4.9 s |
| `_LATEX_MARKUP_RE` | feedback/journal_checker.py:43 | `\thebibliography` with `"\\a[" * 70_000` | 80 KB: 5.3 s |
| `_LATEX_MARKUP_RE` | feedback/rewrite.py:31-33 | `"\\(" * 30_000` | 80 KB: over 30 s |

Realistic prose is fast: 1 MB of text runs through every check in about 0.9 s.

**Fix.**
- Anchor `_NARRATIVE_RE` at word starts with `(?<![\w'’-])` and make the name possessive: `[A-ZÀ-Þ][\w'’\-]++` (Python 3.11 and later).
- Replace `[A-Za-z]*cite[A-Za-z]*` in `_CITE_RE` with `[A-Za-z]+` and test `"cite" in cmd` in Python.
- Bound every bracket and delimiter scan: `\[[^\]\n]{0,200}\]`, `\$[^$]{1,2000}\$`, `\\\(.{1,2000}?\\\)`, and the same for `\[ \]` and `equation`.
- In `parse_bibtex`, find the next `\n@` with one compiled `search(text, pos)` and stop `_closing_index` there, so an unbalanced entry costs only its own length.
- Collect acronym first uses in one pass and cap the count at a few hundred. Compute line offsets once and use `bisect` in `_location`.
- Find `\begin{abstract}` and its `\end` with `str.find`.
- As a backstop, run the checks in a `ProcessPoolExecutor` worker with a timeout (for example 20 s) and kill it on expiry, so a slow pattern costs only its own visitor.

**Test.** tests/test_security_redos.py, 12 cases with a 1 s deadline, plus a passing test that 1 MB of realistic prose finishes within 10 s. Verify again after the manuscripts and rewriting merges.

### SEC-2 (High): no size, page or text limits on uploads

- **DOCX zip bomb.** parsers/docx_parser.py:10 calls `Document(file)`, and python-docx loads every part into memory. A 159 KB file held 120 MB (peak RSS 285 MB). Zeros compress about 1,000 to 1, so a 25 MB upload can ask for about 25 GB and the container is killed, ending every session.
- **PDF.** parsers/pdf_parser.py:10 extracts every page. A 120 KB file with 20,000 blank pages took 1.84 s; a 113 KB flate bomb produced 50,050,000 characters in 26.68 s.
- **LaTeX.** No size limit before pylatexenc, which runs at about 6 s per MB of ordinary LaTeX. 2 MB of plain words took 132 s.
- **Macro expansion (manuscripts branch, not merged).** `expand_text_macros` in parsers/tex_parser.py checks `_MAX_EXPANDED_LENGTH` (5,000,000) only after a whole pass. One 300-character macro used 100,000 times gave 30,100,000 characters in one pass; a 25 MB file would give about 3.75 GB.

**Fix** (parsers/__init__.py, before dispatch):
- Refuse `.tex` and `.bib` files over 5 MB before decoding.
- For DOCX, open the archive with `zipfile` first and refuse more than 1,000 members, more than 100 MB uncompressed in total, or any member over 1 MB with a ratio above 100 to 1. Better still, read only `word/document.xml` (and footnotes) with lxml `iterparse(resolve_entities=False, no_network=True)` and skip media parts entirely.
- For PDF, refuse more than 1,000 pages using `document.page_count` before extracting, and stop once the text passes the cap.
- Cap all extracted text at 2,000,000 characters and refuse with a clear message beyond it.
- In `expand_text_macros`, compute the size of a pass before making it (matches times body length) and stop, or refuse, if it would pass the cap.

**Test.** tests/test_security_uploads.py: DOCX bomb, 3,000-page PDF, flate bomb, 6 MB `.tex`, and the macro cap (skipped until the function exists). Verify again after the manuscripts merge.

### SEC-3 (High): overlapping rewrites overspend the balance

app.py:1296-1305 checks the balance, :1309 calls OpenAI, and :1353-1355 charges afterwards with `min(used, store.balance(email))`. Two tabs that start at the same time both pass the check, and the second charge is capped at whatever is left. Two 600-word rewrites on a 1,000-word balance gave 1,200 words for 1,000 (test below). With N tabs a visitor gets about N times their balance, and the free trial makes this free. The rewriting worktree still charges after the call (its app.py:1367).

**Fix.** Reserve before calling OpenAI: `store.charge(email, needed, "Rewrite")`, which already raises `InsufficientBalance` under `BEGIN IMMEDIATE` or a PostgreSQL advisory lock. After the call, credit back the words of failed passages with `add_words(email, failed, "Refund: paragraphs not rewritten", ref=f"refund:{request_id}")`, using a random `request_id` per request so a rerun cannot refund twice. Remove the `min(...)` cap. Optionally keep one rewrite in flight per account. Changes fall in app.py `run_rewrite` (rewriting) and, if a reservation reference is wanted on `charge`, accounts/store.py (platform).

**Test.** tests/test_security_auth_billing.py::test_overlapping_rewrites_cannot_exceed_the_balance. Passing tests confirm that failed passages are not charged and that a rewrite is refused without enough words.

### SEC-4 (High): the example environment turns on development sign-in

.env.example:6 sets `REDPEN_DEV_MODE=true`. With it, config.py:34 makes every visitor `dev@localhost` (app.py:403-406): one shared account, its history visible to all, and an "Add 5,000 test words" button. A deployment copied from the example gives anyone free OpenAI rewrites. The platform branch refuses development mode when `APP_ENV=production`, but `APP_ENV` defaults to `development`, so the same copy still passes.

**Fix.** Set `REDPEN_DEV_MODE=false` in .env.example with a comment, and make `APP_ENV` default to `production` (or refuse development mode whenever `APP_BASE_URL` is not a localhost address).

**Test.** tests/test_security_config.py::test_example_environment_does_not_turn_on_development_sign_in. Verify after the platform merge.

### SEC-5 (Medium): Crossref calls exceed the public pool limit

feedback/reference_checker.py:342-363 runs two lookups at once with no rate limit, cache or back-off, and `CROSSREF_MAILTO` is empty in .env.example:33. Crossref's public pool allows one concurrent request (5 per second for DOI lookups, 1 per second for queries); the polite pool, with a mailto address, allows three. Crossref says it occasionally blocks clients that misuse the API, and a block would stop reference checks for every user.

**Fix.** Use one worker when `CROSSREF_MAILTO` is empty and up to three when it is set; add a process-wide token bucket (1 query per second public, 3 polite); back off on HTTP 429 using `Retry-After`; cache results by DOI and query for a day; limit each visitor to a few verification runs per hour. Set `CROSSREF_MAILTO` in production.

**Test.** tests/test_security_third_parties.py::test_lookups_respect_the_public_pool_concurrency_limit.

### SEC-6 (Medium): the rewrite charge does not follow OpenAI cost

The charge counts words by spaces (app.py:1298 and :1347-1351), so 1,450 characters joined by commas cost one word while being sent in full. Output is allowed `max_tokens=2000` for every passage (feedback/ai_suggestions.py:64), whatever the passage length. Combined with prompt injection (SEC-17), a request charged at a few words can produce about 2,000 output tokens per passage. There is no timeout set on the client (feedback/ai_suggestions.py:24), so the SDK default applies.

**Fix.** Charge `max(len(text.split()), ceil(len(text) / 6))` words per passage. Set `max_tokens` to about twice the input tokens plus a margin (for example `min(2000, 2 * len(text) // 3 + 100)`). Set an explicit client timeout and record token usage per request (the platform's usage table already has the columns). Set a monthly budget in the OpenAI project.

**Test.** tests/test_security_auth_billing.py::test_charge_follows_the_length_of_the_text and ::test_rewrite_output_budget_follows_the_input. Verify after the rewriting merge.

### SEC-7 (Medium): Streamlit usage statistics and their cookie

`.streamlit/config.toml` does not set `browser.gatherUsageStats`, which defaults to true. Streamlit's frontend then sends usage events from each visitor's browser to `data.streamlit.io` and sets an `ajs_anonymous_id` cookie for a year. That is a third-party analytics transfer that needs consent under PECR and contradicts the privacy notice.

**Fix.** Add `[browser]` with `gatherUsageStats = false`. Then check in the browser's developer tools that no request goes to `data.streamlit.io` and that the cookie is absent.

**Test.** tests/test_security_config.py::test_streamlit_usage_statistics_are_off.

### SEC-8 (Medium): error details shown to visitors

`client.showErrorDetails` defaults to `full`, so an unhandled exception shows its message and traceback, with file paths and possibly text from the document. A database outage (QA-2) breaks every page with such a traceback.

**Fix.** Add `showErrorDetails = "none"` under `[client]` in .streamlit/config.toml, and catch store errors so the free checks keep working without the database (the platform branch adds `DatabaseUnavailable`; verify after merge).

**Test.** tests/test_security_config.py::test_error_details_are_hidden_from_visitors and tests/test_qa_flows.py::test_free_checks_still_work_when_the_database_is_down.

### SEC-9 (Medium): unverified email accepted as the account

app.py:408-409 returns `st.user.get("email")` without checking `email_verified`. The ledger is keyed by email, so an identity provider that returns an unverified address would let one person use another's words. Google normally returns verified addresses, so this matters most if another provider is added, but the claim can be false. Google's guidance is to identify users by `sub`, not email.

**Fix.** Refuse sign-in when `email_verified` is false (the platform branch adds `email_from_identity` in accounts/identity.py, which does this). Longer term, store `sub` with the account.

**Test.** tests/test_security_auth_billing.py::test_unverified_email_is_not_accepted. Verify after the platform merge.

### SEC-10 (Medium): weak or placeholder cookie_secret not refused

Streamlit signs the identity cookies with `cookie_secret` (itsdangerous, salted by cookie name, accepted for 31 days). Anyone who knows the secret can forge a cookie for any email address and spend that account's words. .streamlit/secrets.toml.example:8 holds `REPLACE_WITH_A_LONG_RANDOM_STRING`, and nothing refuses that value at start-up; the platform branch's production check does not read it.

**Fix.** In the production configuration check, read `st.secrets["auth"]["cookie_secret"]` and refuse a value that starts with `REPLACE_WITH` or is shorter than 32 characters. Generate it with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Changing it signs everyone out, which is the right response to a leak.

### SEC-11 (Medium): the free trial can be claimed repeatedly

`ensure_trial` grants the trial once per email (accounts/store.py:199, ledger reference `trial:<email>`). Each new Google account gets a new trial, and in the platform branch `delete_account` deletes the ledger row, so deleting and signing in again grants the trial afresh. With SEC-3 a single trial yields several times its value.

**Fix.** Keep a small table of trial grants keyed by `hash_identity(email)` that account deletion does not remove (legitimate interest; mention it in the privacy notice). Add a daily cap on new trials across the service, and a monthly budget limit in the OpenAI project as the backstop.

### SEC-12 (Low): Markdown injection through file names and .bib keys

`st.write` and `st.error` render Markdown. app.py:991 writes the .bib file name in bold, app.py:1256 writes citation summary lines that include .bib keys, and app.py:193-204 put the uploaded file name into messages. A key such as `![x](https://tracker.invalid/p.png)` makes the visitor's browser load a remote image, revealing their IP address. The visitor sees only their own files, so the risk arises when they check a file someone else prepared.

**Fix.** Put a backslash before each Markdown special character in these strings (a helper in app.py, applied to file names, .bib keys and summary lines), or show them with `st.text` or `st.html(html.escape(...))`.

**Test.** tests/test_security_rendering.py::test_summary_lines_from_the_bib_file_are_not_rendered_as_markdown.

### SEC-13 (Low): uploaded file names written to the log

app.py:192 logs `File extraction failed for %s` with the file name. Names often carry author names or study titles, and hosting logs are kept by the host.

**Fix.** Log the extension and size only: `LOGGER.exception("File extraction failed (%s, %d bytes)", suffix, len(data))`.

**Test.** tests/test_security_logging.py::test_failed_extraction_logs_no_file_name. Passing tests confirm that no manuscript text reaches the log on extraction or OpenAI failures.

### SEC-14 (Low): LaTeX headings kept in the word ledger

app.py:1354 stores `Rewrite: <section label>` as the ledger reason. For LaTeX the label is the `\section` title, so manuscript headings persist in the database after the session, which the privacy notice must then disclose.

**Fix.** Store a fixed reason, such as `Rewrite`, or a canonical category (Abstract, Introduction, Methods, Results, Discussion, Conclusion, Other). Keep the full label in session state only.

**Test.** tests/test_security_auth_billing.py::test_ledger_does_not_keep_manuscript_headings.

### SEC-15 (Low): checkout session id from the URL not validated

app.py:442 passes `session_id` from the query string to `settle_checkouts`, which appends it to the lookup list (billing/service.py:37-38) and calls Stripe with it. Crediting stays safe, because the credit goes to the email recorded in the Stripe session and is idempotent on `stripe:<id>`. But any string, of any length, reaches the Stripe API and the logs.

**Fix.** Accept only `^cs_(test|live)_[A-Za-z0-9]{10,200}$` and ignore anything else.

**Test.** tests/test_security_auth_billing.py::test_malformed_session_ids_are_not_looked_up (four cases).

### SEC-16 (Low): delayed payments dropped; no refund or dispute handling

billing/stripe_gateway.py:92-97 maps `payment_status == "paid"` to paid, `status == "open"` to open, and everything else to expired, after which the pending row is removed (billing/service.py:54-55). A completed checkout with a delayed payment method (`status=complete`, `payment_status=unpaid`) is dropped, and is never credited when the payment clears. Refunds and disputes are not handled, so refunded words stay usable.

**Fix.** Treat complete-but-unpaid as pending. In the platform's webhook, handle `checkout.session.async_payment_succeeded` and `async_payment_failed`, and on `charge.refunded` or `charge.dispute.created` debit the unused words or flag the account. Enable only card payments in Checkout until this is done.

**Test.** tests/test_security_auth_billing.py::test_completed_checkout_awaiting_payment_is_not_dropped. Verify after the platform merge.

### SEC-17 (Low): prompt injection from manuscript text

feedback/ai_suggestions.py:47-56 places the passage inside `---` markers in a single user message, after the instructions. Text in the manuscript (including white text in a PDF) can override the instructions. The output goes only to the same visitor, so the main risks are misleading rewrites of a third party's paper and cost (SEC-6).

**Fix.** Put the instructions in a system message and the passage alone in the user message; validate that numbers, citations and mathematics survive (the rewriting workstream is adding this); cap output tokens as in SEC-6. Verify after the rewriting merge.

### SEC-18 (Low): the Markdown report does not escape content

reports/report_generator.py writes finding text and quotes into Markdown unescaped. The file contains only the visitor's own content and is not rendered by the app, so this is accepted. If the report is ever rendered in the app or shared, escape it as in SEC-12.

### SEC-19 (Medium): unpinned dependencies; audit not yet run

**Status:** Partly fixed. Version ranges let the second CI run install Streamlit 1.68.0 and PyMuPDF 1.28.2, which the code had never run on, and 40 tests failed. Commit e4cdcbf pins every dependency exactly to the tested version (requirements.txt, requirements-webhook.txt and pyproject.toml) and adds a test that requires exact pins and matching shared pins. `pip-audit` has not been run, so the audit part stays open. The evidence below is the original finding.

requirements.txt lists ten packages with no versions except `streamlit>=1.40`, so each deployment installs whatever is current and builds are not reproducible. `pip-audit` and `safety` are not installed here, so no vulnerability audit has been run. Versions installed locally:

streamlit 1.57.0, PyMuPDF 1.26.3, pylatexenc 2.10, openai 1.88.0, reportlab 4.4.2, python-docx 1.2.0, python-dotenv 0.21.0, lxml 5.2.1, tornado 6.4.1, protobuf 4.25.8, pyarrow 24.0.0, requests 2.32.2, urllib3 2.2.2, certifi 2026.4.22, Pillow 10.3.0, jinja2 3.1.4. Not installed: stripe, Authlib, psycopg, sentry-sdk.

**Fix.** Pin direct and transitive versions with a lock file (`pip-compile` or `uv pip compile`), run `pip-audit -r requirements.txt` before each release and in CI, and update monthly.

### SEC-20 (Low): sign-in cookies lack the Secure flag

Streamlit 1.57 sets `_streamlit_user` and `_streamlit_user_tokens` with `HttpOnly` and `SameSite=Lax` but deliberately without `Secure` (streamlit/web/server/starlette/starlette_auth_routes.py:228-249, citing Safari bugs). The values are signed, not encrypted: anyone who obtains the cookie can read the email, name and Google tokens. The default scope (`openid email profile`) limits what the tokens can do.

**Fix.** No code change. Serve the app only over HTTPS (Streamlit Community Cloud serves `*.streamlit.app` over HTTPS) and add HSTS on any host you control, keep the default scopes, and keep `cookie_secret` strong (SEC-10).

### SEC-21 (Low): text after the reference list sent to Crossref

In feedback/reference_checker.py:150-163 the last reference runs to the end of the text. When an appendix follows the reference list, up to 400 characters of it go to Crossref as part of the query (:320).

**Fix.** End the last entry at the first blank line followed by a heading-like line (Appendix, Supplementary, Acknowledgements, a numbered heading), and cap each entry at about 600 characters.

**Test.** tests/test_security_third_parties.py::test_text_after_the_reference_list_is_not_sent.

## Other observations

- **Sentry fallback (platform branch).** analytics/monitoring.py:109-110 retries `sentry_sdk.init` with only the "essential" options when the SDK rejects one. That drops `include_local_variables=False`, so local variables (which can hold manuscript text) would be captured. The `before_send` scrubber removes frame `vars`, which covers this, but add `include_local_variables` to the essential list so the protection does not rest on one function. Verify after merge.
- **Hand-over cookie (platform branch).** `scholarfix_handover` is set by script, so it is readable by scripts on the page. With escaping in place this is acceptable; any future `unsafe_allow_javascript` use must not render user text.
- **Analytics events (platform branch).** Event properties are JSON of up to 2,000 characters. Check after merge that no event records file names, section titles or finding text.
- **Return message.** `?checkout=success` shows "Thank you. Your payment has been recorded." even with no payment. No words are added, so this is cosmetic.
- **Report speed.** reports/pdf_generator.py embeds the 1.3 MB, 1024 x 1024 logo in every report, making each PDF about 1.5 MB and about 1 s to build, and app.py builds the exports on every rerun of the download step. A 200 px logo and building on demand would cut both.
- **Word export.** QA-1: control characters in a section or file name make `generate_tracked_changes_docx` raise (reports/docx_generator.py:52).

## Safeguards in place (tested)

- **SQL.** Every statement in accounts/store.py binds user values as parameters. Twelve injection payloads, including `'; DROP TABLE`, `%`, `_` and NUL, were stored as data, tables stayed intact, and no account could read another's balance or history (tests/test_security_store.py).
- **Ledger integrity.** `charge` takes `BEGIN IMMEDIATE` (SQLite) or a per-account advisory lock (PostgreSQL), refuses overdrafts, and ignores negative amounts. A Stripe reference credits once, and only to the purchaser.
- **HTML escaping.** Every `st.html` that shows user text escapes it: findings, tool cards, verdicts, the rewrite review, diffs and the export step (tests/test_security_rendering.py). The PDF exports turn markup into text and create no link annotations; the Word export keeps markup as literal text.
- **Legal pages.** Loaded from a fixed allow-list in app.py, rendered with `st.markdown` without raw HTML; `?page=../../etc/passwd` shows the landing page.
- **XML.** python-docx does not resolve external entities, and lxml stops entity-expansion loops in 0.01 s.
- **Files.** No temporary files, no disk writes for manuscripts, no reads of `\input` targets, uploads held in memory, 25 MB upload limit.
- **Third parties.** Crossref receives only the DOI or 400 characters of one reference, only for articles, over HTTPS, and only to `api.crossref.org` or `doi.org`, whatever the DOI contains. OpenAI receives only rewritable passages; mathematics blocks are not sent.
- **Logs and secrets.** Extraction and OpenAI failures log no manuscript text. `_PostgresDialect` hides the database URL and `StripeGateway` hides its key in `repr`. No provider key appears in any tracked file.
- **Payments.** Credit is applied only after the server retrieves the Checkout Session from Stripe; success and cancel URLs come from configuration; a replayed return link credits nothing more.
- **Sign-in.** Rewrites need sign-in; development test words are only given in development mode; the XSRF cookie stays on, and CORS protection is not disabled.

## Matters for the owner to confirm

These need an account setting, a contract or legal advice, and code cannot settle them.

1. **OpenAI.** In the organisation's data controls, confirm that sharing API inputs and outputs for model improvement is off. Accept OpenAI's data processing addendum. Decide whether to apply for zero data retention, which OpenAI grants on approval for eligible endpoints. Set a monthly budget and usage alerts on the project.
2. **Stripe.** Stripe's DPA is part of the Stripe services agreement; confirm the account is in the operator's legal name. Decide the refund policy and, for consumers, how to obtain the express consent and acknowledgement that end the 14-day cancellation right for digital content (see the editor notes in assets/legal/terms.md). Refunds now remove the unspent words (SEC-16), but disputes are not handled: watch for them in the dashboard and adjust the ledger by hand if one is lost.
3. **Google.** Complete the OAuth consent screen with the app name and the privacy and terms URLs, keep the default scopes, and restrict the redirect URI to the production address.
4. **Hosting.** Confirm that Streamlit Community Cloud's terms allow this commercial use, where it processes data, and whether it offers a DPA. Its trust page names no region. If the Stripe webhook runs elsewhere, the same questions apply to that host.
5. **Database.** Name the provider and region, and confirm its DPA, encryption at rest, TLS (`sslmode=require` in `DATABASE_URL`) and backup retention.
6. **Sentry**, if used: DPA and data region.
7. **Retention.** Set how long purchase records are kept for accounting and tax, and state the period in the privacy notice.
8. **Regulator.** Name the supervisory authority, check whether the operator must pay the ICO data protection fee, and take advice on an EU representative if serving EU users without an EU establishment.
9. **Secrets and settings.** Generate a strong `cookie_secret` (SEC-10; production now refuses a weak one), set `CROSSREF_MAILTO` to a monitored address (SEC-5), set `REDPEN_DEV_MODE=false` and `APP_ENV=production` (SEC-4).
10. **Browser check after SEC-7.** On the live site, confirm in developer tools that only `_streamlit_xsrf` is set before sign-in, that `_streamlit_user` and `_streamlit_user_tokens` (possibly split into numbered parts) and `scholarfix_handover` appear only around sign-in, and that no request goes to `data.streamlit.io`.
11. **Dependencies (SEC-19).** Before each release, run `pip-audit -r requirements.txt -r requirements-webhook.txt` in a clean virtual environment, and consider a lock file.

## Legal pages

assets/legal/privacy.md and terms.md now describe the app as built, including the platform changes that are not yet merged; the editor comment at the top of each lists what to check again after the merges. Only the operator's legal name, address, company number, effective date, supervisory authority, governing law and courts, liability cap and refund policy remain, each as a visible `[OWNER: ...]` placeholder. tests/test_legal_pages.py checks that no other placeholder or bracketed text remains and that the key disclosures are present.

No separate cookie page was added: the privacy notice has a cookies section, so `LEGAL_PAGES` in app.py needs no change.

## Sources

All read on 11 and 12 December 2026, in one session that ran past midnight.

- OpenAI, "Your data" (API data controls): https://developers.openai.com/api/docs/guides/your-data, reached from https://platform.openai.com/docs/guides/your-data. API data is not used for training unless the customer opts in; abuse-monitoring logs are kept for up to 30 days; `/v1/chat/completions` keeps no application state and is eligible for zero data retention with approval.
- OpenAI, "Enterprise privacy": https://openai.com/enterprise-privacy/ (page dated 8 January 2026). No training on business data by default; API inputs and outputs kept for up to 30 days; a DPA is available; the API platform has a SOC 2 Type 2 report.
- Crossref, "Access and authentication": https://www.crossref.org/documentation/retrieve-metadata/rest-api/access-and-authentication/ (updated 16 October 2025). Public pool: DOI lookups 5 per second, other requests 1 per second, concurrency 1. Polite pool (mailto): 10 per second and 3 per second, concurrency 3.
- Crossref, "Tips for using the Crossref REST API": https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api/ (updated 24 October 2025). Cache results, back off on 429, and expect blocks for misuse.
- Stripe, Privacy Policy: https://stripe.com/gb/privacy (last updated 28 April 2026). Stripe acts as processor and, for some purposes, controller; transfers rely on the EU Standard Contractual Clauses, the UK International Data Transfer Addendum and the EU-US Data Privacy Framework.
- Stripe, Data Processing Agreement: https://stripe.com/gb/legal/dpa (last updated 28 September 2026). Incorporated by reference into the services agreement; processor for the user, controller for fraud prevention and compliance.
- Google, "OpenID Connect": https://developers.google.com/identity/openid-connect/openid-connect (no date shown). Lists the ID token claims (`sub`, `email`, `email_verified`, `name`, `picture` and others) and advises identifying users by `sub`.
- Streamlit, "Trust and security" (Community Cloud): https://docs.streamlit.io/deploy/streamlit-community-cloud/get-started/trust-and-security. Hosted on IaaS providers, region not named; encryption in transit and AES-256 at rest.
- Streamlit, "config.toml": https://docs.streamlit.io/develop/api-reference/configuration/config.toml. `browser.gatherUsageStats` defaults to true and `client.showErrorDetails` to `full`.
