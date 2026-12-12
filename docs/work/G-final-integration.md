# G: final integration

Branch `launch/phase1`, 12 December 2026. This pass wired the manuscripts workstream into the
app, carried Word equation markers through rewriting and export, fixed SEC-1, SEC-2, SEC-5
and SEC-21, and made non-UTF-8 LaTeX readable. No Crossref, OpenAI, Stripe or other external
call was made, and no secret was read.

## Commits

| Commit | Change |
| --- | --- |
| ac8dd49 | SEC-1: keep the remaining checks linear on hostile input |
| bba4ba7 | SEC-21: send only reference text to Crossref, whatever follows the list |
| 69ba05b | SEC-5: keep Crossref lookups within its pool limits |
| ab3c190 | SEC-2: limit what an upload may unpack to, and say so plainly |
| 0d8bf14 | Read non-UTF-8 LaTeX and .bib files without losing their accents |
| bba6f13 | Keep Word equation markers through rewriting and export |
| a9699b6 | Show extraction quality and finding confidence in the app |

## Results

Run with `SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o
addopts="" -W ignore -q`.

- Before: 5 failed, 770 passed, 26 skipped, 16 xfailed.
- After: 855 passed, 26 skipped, 0 xfailed, 0 failed.

The skips are 25 PostgreSQL variants (`TEST_DATABASE_URL` not set) and one test that needs
LibreOffice. No strict xfail is left. Ruff reports six errors, all E402 in
scripts/benchmark.py.

## Limits (config.py, each with an environment override)

| Setting | Default | Checked |
| --- | --- | --- |
| `MAX_PDF_PAGES` | 1,000 | from `page_count`, before any page is read |
| `MAX_EXTRACTED_CHARS` | 2,000,000 (about 300,000 words) | PDF page by page; Word and LaTeX after reading |
| `MAX_DOCX_UNPACKED_MB` | 100 | declared sizes first, then actual sizes in 1 MB pieces; at most 1,000 parts |
| `MAX_PDF_PAGE_MB` | 10 | each page's FlateDecode content, unpacked in pieces before layout |
| `MAX_LATEX_MB` | 5 | .tex and .bib bytes, before decoding |
| `MAX_MACRO_EXPANSION_CHARS` | 5,000,000 | substitution by substitution |
| `REFERENCE_CHECKS_PER_HOUR` | 5 | verification runs per session |

The parsers raise `parsers.limits.DocumentTooLarge`, a `ValueError` with a `kind`; app.py maps
each kind to a message that says which limit the file met and what to do.

## Decisions worth knowing

**SEC-1.** Two of the twelve cases (narrative citations, repeated words) were already fast
after the manuscripts merge and were failing as XPASS; the brief expected them to be slow.
The other ten were fixed. Each new pattern was compared with the old one on random inputs.
Differences remain only for nested `\[` or `\(` openers in rewrite planning (the new pattern
takes the innermost pair) and for `@type(...)` BibTeX entries containing a line that starts
with `@` (the entry now ends there). At 3 MB of hostile input the slowest check
takes 1.9 s (`parse_bibtex`); the new growth test holds each to 5 s at 1 MB.

**SEC-21.** The original test already passed after the manuscripts merge. Nine new cases
(back-matter headings, a numbered heading and an unheaded paragraph after numbered and
author-year lists) failed on the old code and pass now.

**SEC-5.** The concurrency slots are process-wide, so all sessions together keep to
Crossref's limit (one request at a time in the public pool, three with `CROSSREF_MAILTO`).
Requests are spaced to 5 DOI lookups or 1 search a second (public) and 10 or 3 (polite). A 429
or 503 holds back every request for the Retry-After time (else 2, 4, 8 s); a wait over 60 s is
not made. After a final 429 the rest of the run is not sent. Results are not cached between
sessions, because the privacy notice says nothing from a manuscript outlives its session.

**SEC-2.** The review proposed refusing any Word part over 1 MB packed beyond 100 to 1. That
refused the QA suite's 4,000-paragraph thesis, whose XML packs past 100 to 1, so the ratio
check starts at 10 MB and the 100 MB total does the rest.

**Encoding.** `decode_text` reads a byte-order mark (UTF-8, UTF-16, UTF-32) when present,
recognises UTF-16 without one, and otherwise reads UTF-8 with each invalid byte taken as
Windows-1252. A Latin-1 file keeps its accents and a mostly UTF-8 file with stray Latin-1 bytes
keeps both. The .bib upload uses the same function.

**Equation markers.** A Word paragraph of nothing but `[equation]` markers (a displayed
equation, with its number) is now a passage that is not rewritten; before, `split_paragraphs`
dropped it as a heading. A rewrite must keep the number of markers or it is rejected as
"maths". The prompt explains the markers only when a passage has one. The tracked-changes
export builds a new document, so the marker stays as unchanged text and a note says equations
are not copied.

**Quality notice.** For a PDF rated fair or poor the notice recommends the Word or LaTeX file;
for a Word or LaTeX file it asks the author to check the extracted text, since recommending
the other format would not help. The UX workstream's progress status and upload messages
are unchanged.

## Test expectations changed

1. tests/test_qa_documents.py::test_unusual_encodings_go_through_checks_and_exports expected
   U+FFFD in the Latin-1 and invalid-UTF-8 cases. That assumes UTF-8 with replacement; under
   the Windows-1252 fallback the brief asked for, those bytes are real characters (é, ÿ, þ).
   It now checks the decoded text, and a new parametrised test checks that the bytes
   Windows-1252 leaves undefined do become U+FFFD.
2. tests/test_user_journey.py::test_repeated_failure_for_the_same_file_does_not_read_it_again
   patched `app.extract_document`, which `load_document` no longer calls; the patch now
   targets `extract_document_with_quality`. Left alone, the test would have passed without
   testing anything.
3. tests/test_accessibility_css.py checks the contrast of the new `.finding-confidence` text.
4. Strict xfail markers removed: SEC-1 (the whole file), SEC-2 (five), SEC-5 and SEC-21.

## Left open

- SEC-1: no process-worker backstop with a timeout; a future slow pattern would again stall
  every session.
- SEC-2: PDF content streams with filters other than FlateDecode alone, or encrypted ones,
  are not measured before layout; the per-page character limit still stops the file after
  that page. python-docx still loads every part (now at most 100 MB).
- SEC-5: the run limit is per session, so a visitor can reset it with a new session; the
  process-wide pacing still bounds the traffic. Set `CROSSREF_MAILTO` in production.
- The PDF and Word reports do not yet print the confidence label or the quality notice.
- Rewrite planning for Word and PDF text still drops headings (pre-existing behaviour).
