# F: security and payment fixes

Branch `launch/phase1`, 12 December 2026. This pass repaired the test suite after the
workstream merges and fixed the findings in docs/SECURITY_REVIEW.md that fall outside the
manuscripts workstream. SEC-1, SEC-2, SEC-5 and SEC-21 were out of scope and keep their
strict xfail tests. No OpenAI, Stripe or other external call was made, and no secret was read.

## Commits

| Commit | Change |
| --- | --- |
| b45c7df | Repair the suite after the merges; retire the xfails of SEC-9, SEC-13, SEC-14, SEC-16 (delayed payments), QA-1 and QA-2 |
| e2fceb1 | SEC-3: reserve rewrite words before the OpenAI call |
| c964b4b | SEC-6: charge by length as well as words; size the output budget |
| e29b52c | SEC-4, SEC-7, SEC-8, SEC-10: deployment settings |
| 2c81009 | SEC-11: one free trial per email, kept through account deletion |
| c7e81a3 | SEC-15: look up a returned checkout only if it is the account's own |
| 1330314 | SEC-16: remove refunded words through the webhook |
| 4c13564 | SEC-12: escape user text shown through Markdown |

## Results

Run with `SCHOLARFIX_DB_PATH=$(mktemp -d)/t.db python3 -m pytest -p no:cacheprovider -o
addopts="" -W ignore -q`.

- Before: 36 failed, 515 passed, 20 skipped, 31 xfailed.
- After: 615 passed, 27 skipped, 18 xfailed, 0 failed.

The 18 xfails are SEC-1 (12), SEC-2 (4), SEC-5 (1) and SEC-21 (1). The seven extra skips are
the PostgreSQL variants of new store tests; psycopg is not installed here, so no PostgreSQL
test ran. Ruff reports only the seven known errors in scripts/benchmark.py and
tests/test_parsers_optional.py.

## Decisions worth knowing

**SEC-3.** `AccountStore.reserve` charges the words a part could use, under the per-account
lock, with the reference `reserve:<uuid>`. After validation, `release` returns the words of
paragraphs that were not rewritten as one credit with the reference `release:<uuid>`, which
can be applied once and never exceeds the reservation. If the database is down at that
moment, the release waits in the session and is retried on the next page run. If the process
dies between the two, the customer loses at most one request's reservation, which
`REWRITE_MAX_WORDS_PER_REQUEST` caps. The figures shown are unchanged.

**SEC-6.** A passage is charged `max(words, ceil(characters / 10))`. The review suggested
dividing by 6, but academic prose with long technical terms often runs above six characters a
word, so that rule would charge ordinary text more than its word count and contradict the
advertised "one word per word". At 10, the sample paper's 318 words still cost 318, while
1,450 characters joined by commas cost 145 words instead of one. The output budget is two
thirds of the passage's characters plus 100 tokens, capped at 4,096; a 1,500-character passage
gets 1,100.

**SEC-4.** Development sign-in needs `REDPEN_DEV_MODE=true`, an `APP_ENV` other than
production, and an `APP_BASE_URL` whose host is `localhost`, `127.0.0.1` or `::1`. The
default base URL is `http://localhost:8501`, so local work needs only the flag. Elsewhere the
flag is ignored and `validate` logs a non-critical warning.

**SEC-11.** Migration 3 adds `trial_grants`, keyed by the salted email hash that analytics
uses. Deletion keeps it. Changing `ANALYTICS_SALT` would make old grants unrecognisable, so the
salt must stay fixed. A fresh Google account still gets a trial; a daily cap on new trials
across the service was not added.

**SEC-16.** Migration 4 adds `payment_intent`, `refunded_amount`, `refunded_words` and
`refunded_at` to `purchases`. On `charge.refunded` the webhook matches the PaymentIntent to a
credited purchase and removes the words the refund covers (the whole pack, or a proportional
share rounded down for a partial refund), only the increase since the last recorded refund,
and never more than the balance. If the account also holds trial words, those can be taken
when the pack's own words are spent; the rule is "up to the pack's words, never below zero".
Disputes are not handled.

**SEC-12.** `app.md_text` escapes Markdown and Streamlit specials but leaves full stops and
hyphens, so file names read normally and the existing messages ("We could not open
broken.pdf.") are unchanged.

**SEC-17** needed no change. The rewriting merge already puts the instructions in a system
message (feedback/ai_suggestions.py `system_prompt`), the passage alone in the user message
between markers with a random tag (`build_messages`, `secrets.token_hex(4)`), validates every
rewrite for citations, references, mathematics, numbers, links, LaTeX and length
(feedback/rewrite.py `check_rewrite`), sets a 60 s client timeout, and now caps the output
(SEC-6). Tests: test_rewrite_validation.py::test_prompt_keeps_passage_out_of_the_instructions
and ::test_prompt_markers_cannot_be_guessed_by_the_manuscript, and
test_rewrite_recovery.py::test_model_that_obeys_an_injected_instruction_is_rejected. This
limits injection; it cannot rule it out.

## Test expectations that changed

No test was deleted or weakened. These expectations changed, each for a stated reason.

1. test_integration_wiring.py::test_charge_outage_still_shows_the_rewrite asserted that a
   rewrite is free when the charge fails after the OpenAI call. Under SEC-3 the words are
   held before the call, so that state cannot arise. The test now covers the outage that can:
   the release fails, the rewrite is still shown, the note says the balance could not be
   updated, and the held words come back once the database returns.
2. test_security_auth_billing.py::test_rewrite_output_budget_follows_the_input read
   `max_tokens`. The rewriting merge replaced it with `max_completion_tokens`, the current
   OpenAI parameter; the bound asserted is unchanged.
3. test_rewrite_recovery.py asserted a fixed floor of 512 output tokens for every passage.
   SEC-6 makes the budget follow the input, so it now asserts the budget computed for the
   passage sent.
4. test_accounts_and_billing.py::test_settle_credits_the_buyer_not_the_visitor expected a
   visitor's return link to credit the buyer by looking up a session the visitor never
   started. SEC-15 forbids that lookup. The test now checks that the visitor's link reads
   nothing and the buyer's own settlement credits the buyer.
5. test_config_and_hygiene.py::test_dev_mode_is_off_unless_asked_for now also clears
   `APP_BASE_URL`, so a value in the developer's shell cannot change the result under SEC-4.
6. The rewrite fakes in test_security_auth_billing.py predated the current `RewriteItem`
   contract (`failure`, and `words_charged` set only for validated rewrites), so they charged
   nothing or raised. They now return items in that shape; the assertions are unchanged.
7. test_security_third_parties.py: the fake OpenAI client returned "Rewritten passage.",
   which fails the length check, so each chosen passage was retried once (four requests for
   two passages). The fake now returns a faithful rewrite. The assertion that only the chosen
   passages are sent is unchanged.
8. test_qa_documents.py::test_an_upload_replaces_the_previous_document_completely used
   documents shorter than the 20-word minimum that the experience workstream added, so the
   second upload was refused. Filler text brings each over the minimum.
9. test_security_logging.py: the fake psycopg module lacked `OperationalError` and
   `InterfaceError`, which the real module has and the store catches.

Two tests also gained isolation from earlier tests, because bare-mode session state persists
within one process: test_qa_flows.py::test_rewrite_with_openai_unavailable_charges_nothing
and the `rewrite_harness` fixture now restore the rewrite state they touch.

## For the owner

- Run `python scripts/init_db.py` on deployment: migrations 3 (`trial_grants`) and 4 (refund
  columns) are new. Both only add objects.
- Add `charge.refunded` to the Stripe webhook endpoint (docs/DEPLOYMENT_GUIDE.md, section 5),
  in test and live mode. Watch for disputes in the dashboard; they are not handled.
- SEC-10: generate the production `cookie_secret` with
  `python -c "import secrets; print(secrets.token_urlsafe(48))"`. The app now refuses to start
  in production with the placeholder or anything under 32 characters.
- SEC-19: pip-audit is not installed here and was not installed. requirements.txt pins each
  package between the tested version and the next major release (streamlit 1.57, PyMuPDF
  1.26.3, pylatexenc 2.10, openai 1.88, reportlab 4.4.2, python-docx 1.2, python-dotenv 0.21,
  stripe 17.1, Authlib 1.9, psycopg 3.3; webhook: starlette 0.46, uvicorn 0.34). Before each
  release, in a clean virtual environment, run `pip install pip-audit` and
  `pip-audit -r requirements.txt -r requirements-webhook.txt`, and consider a lock file from
  `pip-compile` or `uv pip compile`.
- SEC-20: no code change is possible, since Streamlit sets its sign-in cookies without
  `Secure`. Serve the app only over HTTPS, add HSTS on any host you control, and confirm in
  the browser's developer tools on the live site that the cookies are sent only over HTTPS.
- SEC-7: confirm on the live site that no request goes to `data.streamlit.io` and no
  `ajs_anonymous_id` cookie is set.
- PostgreSQL: the new store code and migrations were run on SQLite only. Run the suite once
  with `TEST_DATABASE_URL` set to a disposable PostgreSQL database.
