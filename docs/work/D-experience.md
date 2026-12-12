# D-experience: the visitor's journey

Branch `worktree-agent-af12f4704371dbcac`. Files changed: `app.py` (outside the functions reserved for other workstreams), `assets/style.css`, and two new test files. No existing test was changed.

## Friction found and what changed

I walked the journey with AppTest and in a browser (landing, sample, report, improve, download, information pages, a broken upload, 375 px wide).

| Friction | Change |
| --- | --- |
| Severity was a coloured edge on each card, with the label only on the group heading. | Each finding card carries a text pill (for example "Fix before submitting") as well as its colour. |
| A quote's location was small grey text with no label, and was blank for some. | "Where: Introduction · 78 words". Quotes with no section say "section not identified". |
| "What we checked" was hidden when a manuscript had no citations, and listed only citation counts. | It always shows. It lists every check, whether it ran ("Done" or "Not run") and what it covered, including the ones that need the author to ask (BibTeX, Crossref, journal limits). It opens by default when there are no findings. |
| A clean report was a verdict and nothing else. | An "All clear" panel says what an empty report means and points to the checked list. The verdict now names abstract length and notation, which the code does check. |
| PDF text can be out of order, and nothing said so. | A caption on PDF reports explains this and points to the extracted text. The FAQ and How it works pages say the same. |
| Extraction ran with no progress shown. | `st.status` shows "Extracting the text" and "Checking citations...". |
| Upload errors were two generic messages. | `upload_problem()` gives separate messages for unreadable, empty, scanned PDF, too short (under 20 words), too long and over 25 MB. Each says what happened and what to do. A file that fails is not read again on every rerun. |
| The Crossref outage message did not say what was kept. | `SERVICE_MESSAGES` has messages for Crossref, rewriting and the account service. |
| A failure inside the rewrite call, or in reading the balance, produced a stack trace. | `render_improve_step` catches both and shows `SERVICE_MESSAGES`. |
| Signed-in users learned they lacked words only after pressing "Suggest a rewrite". | The Improve step shows the size of the chosen part against the balance, with a warning if it may not fit. |
| Signed-out visitors reached a dead end on the Improve step. | A "Go to the downloads" button sits beside "Sign in to continue". |
| The sample's export step said "ask for a rewrite", which needs sign-in. | The sample offers an example Word file with tracked changes, built from the worked example. The text says it was written for the example and no AI service was used. The sample is labelled as synthetic with deliberate mistakes on the landing page and in the report. |
| After downloading there was no way on. | "Check another manuscript" on the download step, with a reminder that nothing is kept. |
| A PDF or Word build failure crashed the step. | `build_download()` catches it and shows a message; the other downloads stay available. |
| Pricing showed no packs card when none were on sale, and the page did not mention Stripe. | "Word packs are not on sale yet" appears when no pack can be bought; payment by Stripe and no card details seen. |
| The FAQ said "Nobody" sees the text. | Reworded: the app runs on a hosting service; OpenAI and Crossref receive data only when asked. |
| Footer text was 2.5:1 contrast. | Now 4.8:1. Other grey text moved to `#596273` (5.5:1 or better). The dashed upload border is now `#6366f1`. |
| Focus was visible only on some controls, and not at all on the example cards (the button is invisible and covers the card). | A 3 px ring on all links and controls; on the example cards the ring is drawn on the card when its hidden button has keyboard focus (checked in the browser with a real Tab key press). |
| Headings were `div`s. | Page titles, section titles, finding groups and the document name are `h1` or `h2`. Navigation has `aria-label` and `aria-current`. |
| At 375 px the fourth tab ("About") was cut off. | The tabs wrap onto a second line. No horizontal scroll on any step. |

## Finding feedback

Each finding has "Useful" and "Not right" tertiary buttons with icons, under the card. The choice goes to `st.session_state["finding_feedback"][key]` as a boolean. The key is `finding_key(finding)`, the first 10 hex characters of a SHA-1 of severity, category and title. `record_finding_feedback(finding, useful)` only stores the choice, as asked. After a click the buttons are replaced by "Thanks, noted as useful." and a "Change" button, which removes the entry. Feedback is cleared when a new document loads, because it belongs to that report. Titles include counts ("2 acronyms never spelled out"), so the key changes if the count changes.

Accessibility note: Streamlit buttons cannot take an `aria-label`, so the buttons are named "Useful" and "Not right" and rely on their position after the finding card. A screen-reader user hears them straight after the finding.

## Tests

New: `tests/test_user_journey.py` (30 tests) and `tests/test_accessibility_css.py` (4).

- Landing, sample report, severity text, locations, what-we-checked, empty report.
- Feedback: key stability, click, acknowledgement, change, reset on new document, `record_finding_feedback` in session state.
- Signed-out Improve step and the way on, export with the example Word file, no example for an uploaded file, "Check another manuscript".
- The four information pages render, and the pricing, questions and how-it-works wording.
- Errors: empty `.docx`, blank `.tex`, unreadable PDF, scanned PDF message, very short text, too large, too long, failure that leaves the open report alone, a repeat failure not re-read, service messages, a Crossref outage.
- CSS: WCAG AA contrast for the text colours, focus ring rules, card focus ring, forced-colours rule.

Counts: baseline 113 passed, 12 skipped. Final 147 passed, 12 skipped (`SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o addopts="" -W ignore -q`). Ruff is clean on `app.py` and the changed tests.

Tests run with `REDPEN_DEV_MODE=true` in the environment too; the fixture forces signed-out.

## What was checked where

In a browser (Streamlit 1.57 on port 8790, stopped afterwards; signed in as the development account): landing at desktop and 375 px, opening the sample, the report with severity pills, feedback click and acknowledgement, the What we checked panel, the Improve and Download steps, the pricing page, keyboard focus on an example card, an unreadable upload (file chosen through the page), horizontal overflow on each step at 375 px.

With AppTest only: everything signed out (the browser ran in development mode, which signs in), the empty, scanned, too-short, too-long and too-large messages, the Crossref outage, the account-service message, PDF and Word build failures, and the empty-report state. A real PDF with two columns was not tried. Nothing was tested with a screen reader.

## Requests to the lead

1. **Account service failure in `main()`.** `sync_account()` and `render_account()` call the store with no guard, so an unavailable database stops the app before any of my code runs. I could not edit them. Suggested wrapper in `main()` around `sync_account()`:

   ```python
   try:
       sync_account()
   except Exception:
       LOGGER.exception("The account service is unavailable")
       st.error(SERVICE_MESSAGES["accounts"])
   ```

   and in `render_account`, show the sign-in button, or a plain "Account unavailable" caption, when `store.balance(email)` raises. `render_improve_step` already handles its own balance read.
2. **Connect feedback to analytics.** In `record_finding_feedback` (app.py), add the call after the session-state line. Send the key, severity, category and `useful` only, never the title text if it holds manuscript wording (titles do not today).
3. **Sign-in wording.** The signed-out Improve step says "Signing in reloads the page, so you will need to upload your manuscript again." Change it when the sign-in hand-over lands (two sentences in `render_improve_step`).
4. **Rewrite errors.** `run_rewrite` shows its own "We could not produce a rewrite just now" message. When the rewriting workstream finishes, consider using `SERVICE_MESSAGES["rewrite"]` there, which also tells the user to check their balance. `render_improve_step` wraps the `run_rewrite(...)` call in a try/except; if that call's signature changes, keep the wrapper.
5. **Merge note.** My edits in `render_improve_step` are three small blocks: the signed-out buttons, the balance caption before `Suggest a rewrite`, and the try/except around `run_rewrite`. `render_export_step` is now a wrapper around `render_export_cards`.
6. **Pricing copy depends on `billing_gateway()` and `plan_price`.** When Stripe is configured the Pricing page lists the packs; otherwise it says they are not on sale. Check this on the live site.
7. **Spot to review.** The Terms and privacy notice are outside my files. The FAQ now points to the privacy notice for OpenAI and Crossref terms; make sure the notice covers them.
8. `docs/INITIAL_AUDIT.md` was read from the main checkout and not copied. Findings from it that touch this work: PDF extraction warning (done), no feedback on findings (done), upload limits (size, minimum and maximum text added in `app.py`; no page-count limit).
