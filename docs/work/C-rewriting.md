# Workstream C: AI rewriting

Branch `worktree-agent-adea063cf072b8896`, from `8d99a82`. 12 December 2026.

## What changed and why

**OpenAI client** (`feedback/ai_suggestions.py`, `config.py`). `get_client` builds the SDK client with `timeout=OPENAI_TIMEOUT_SECONDS` (60 s read, 10 s connect) and `max_retries=OPENAI_MAX_RETRIES` (2). Retries are the SDK's own: it retries 408, 409, 429, 5xx, timeouts and dropped connections with exponential backoff (0.5 s doubling to 8 s, with jitter) and honours `Retry-After`. The SDK also retries a 429 for an exhausted quota, which never clears by waiting, so an httpx response hook marks an `insufficient_quota` 429 with the SDK's own `x-should-retry: false` header. A test confirms the effect: three requests without the hook, one with it. `request_rewrite` sorts failures into three kinds: `unavailable` (quota, 401, 403, 404 such as a wrong model name), `service` (timeouts, connection errors, 429, 5xx after the retries) and `request` (anything else, such as a 400). Error details name the exception, status and error code only, never manuscript text. Each response's `prompt_tokens` and `completion_tokens` are kept, and `estimate_cost_micro_usd` prices them from config. The request now uses `max_completion_tokens`, sized to the passage (512 to 4,096 tokens), in place of a fixed `max_tokens=2000`.

**Prompt and injection guard.** The instructions are the system message. The passage is the user message, between `<<<PASSAGE tag>>>` and `<<<END tag>>>`, where the tag is 8 random hex characters for each request, so text in a manuscript cannot close the passage early. The system prompt says the passage is the author's text to be rewritten and never an instruction, including requests addressed to the model. It lists what must stay character for character (citations, labels, cross-references, numbers with units, equations and LaTeX commands, URLs and DOIs), asks for technical terms, meaning and intent to be kept and claims not to be strengthened or weakened, forbids adding or removing references, results, numbers or claims, and asks for the passage alone. The LaTeX instruction is unchanged.

**Spelling: detected from the text.** I chose detection over offering a choice. It needs no new control, and the controls in `render_improve_step` are outside my files. The author's own spelling is also the best evidence of what they want. `detect_spelling` counts spellings that differ between British and American English (colour/color, analyse/analyze, centre/center, modelled/modeled, -isation, defence/defense and similar) across the whole section, and the prompt then says "Keep British spelling" or "Keep American spelling". When there is no clear sign, it says to keep the author's spelling as it is. `-ize` is not counted as American, because Oxford spelling uses it with otherwise British spelling, and the British instruction tells the model to keep `-ise` or `-ize` as the author has them.

**Output checks** (`feedback/rewrite.py`, `check_rewrite`). Each rewrite is compared with its passage, deterministically:

- citations: `\cite`-family commands with their keys and options, numbered citations such as `[3]` and `[2–5]`, and author–year citations in both narrative and parenthetical form, which are normalised so that "Smith et al. (2020)" and "(Smith et al., 2020)" count as the same citation; compared with their counts;
- `\label`, with counts, and `\ref`, `\eqref`, `\cref` and similar;
- inline and display mathematics (LaTeX only, where `$` is maths), plus Greek letters, operators, arrows and super- and subscripts in any text;
- numbers with an attached unit (`5 m/s`, `25 °C`, `50\%`, `.05`); spacing between number and unit is ignored;
- URLs and DOIs;
- LaTeX command names and comments (LaTeX only);
- length between half and one and a half times the original's word count, plus 10 words;
- remarks from the model ("Here is the rewritten passage:", "As an AI language model", "Note:", the passage markers, code fences), unless the original contains the same text.

The rewrite must keep everything in each list and add nothing. A rejected rewrite is requested once more with a reminder of what went wrong. If the second attempt fails, the paragraph keeps its original text, `item.failure` holds a code and `item.reason` a short explanation, such as "would have changed a number or unit". Wrapping code fences and quotation marks are removed before the checks.

**Batch behaviour.** A failure that would repeat (`unavailable` or `service`) stops the batch: passages not yet sent are marked "not sent, because the rewriting service stopped responding", and finished ones are kept. A passage over 6,000 characters (a long LaTeX block) is no longer cut and sent. It is marked "too long to rewrite in one piece", because the old truncation replaced the whole paragraph with a rewrite of its first part. `rewrite_passages(allowance=...)` raises `InsufficientCredit` before creating a client or sending anything. `limit_passages` also takes a word cap, `REWRITE_MAX_WORDS_PER_REQUEST` (3,000).

**Usage.** `RewriteItem` gains `failure`, `reason`, `words_charged`, `input_tokens`, `output_tokens` and `requests`. `rewrite_usage(items, model)` returns a `RewriteUsage` with `model`, `words_charged`, `input_tokens`, `output_tokens`, `cost_micro_usd`, `requests`, `passages_rewritten` and `passages_failed`. Tokens of rejected attempts count towards the cost; only validated rewrites count towards `words_charged`.

**`app.py`** (only `run_rewrite`, `render_rewrite_review` and REWRITE_* constants). `run_rewrite` checks the allowance before any request, passes `allowance=balance` as a second guard, and charges `usage.words_charged`, which covers validated rewrites only. If nothing was rewritten because of a service failure, it shows "Rewriting is temporarily unavailable. No words have been used." (quota or configuration) or "We could not produce a rewrite just now. No words have been used.", and stores nothing. A section with no prose long enough gets a warning instead of an empty review. The note after a rewrite says how many paragraphs were kept and not charged, and whether the service stopped part of the way through. `render_rewrite_review` has an expander listing each paragraph that was not rewritten, with its first 12 words (escaped) and the reason. New constants: `REWRITE_UNAVAILABLE`, `REWRITE_FAILED`, `REWRITE_SERVICE_FAILURES`. Two imports are local to `run_rewrite` so that I did not touch the shared import block (see the requests below).

**Word export** (`reports/docx_generator.py`). The file already had real revision markup. Text is now cleaned of XML-illegal characters (control characters become spaces; lone surrogates, U+FFFE and U+FFFF are removed) before the diff, so they no longer leave empty deletions, and the page is A4 instead of US Letter.

**Clean rewrite PDF** (`reports/pdf_generator.py`, `generate_clean_rewrite_pdf` only). The built-in Times font dropped letters outside Western European sets: Ł, ź, ğ, ő, ţ, ℏ, subscripts and angle brackets came out as boxes. The clean PDF now registers a Unicode serif TrueType font when it finds one: `assets/fonts`, then matplotlib's DejaVu Serif, then the usual Linux font folders, then macOS's Times New Roman. It falls back to Times otherwise. With DejaVu Serif, only ℓ was missing from my test set. `generate_report_pdf` is unchanged.

**`config.py`**, appended under `# AI rewriting`: `OPENAI_TIMEOUT_SECONDS` (60), `OPENAI_MAX_RETRIES` (2), `REWRITE_MAX_WORDS_PER_REQUEST` (3,000), `OPENAI_PUBLISHED_PRICES_USD_PER_MTOK` (gpt-4o, gpt-4o-mini, gpt-4.1 and gpt-4.1-mini, read 11 December 2026), and `OPENAI_INPUT_USD_PER_MTOK` and `OPENAI_OUTPUT_USD_PER_MTOK`, which default to the configured model's listed price ($2.50 and $10.00 for gpt-4o). An unlisted model is costed at the gpt-4o price unless the two variables are set.

**`docs/UNIT_ECONOMICS.md`**. Sources with dates, tokens measured with tiktoken, cost per 1,000 words for four models in three cases, recommended prices (£9 for 10,000 words, £29 for 50,000, labelled as recommendations), margins over a range of prices with VAT and card types, and the cost of the free trial. In short: the fixed prompt is about 360 tokens per request, so short passages cost more per word. gpt-4o costs £0.020 to £0.063 per 1,000 charged words. Gross margin at the recommended prices stays at 79% or more in every case modelled.

## Tests

Final run: **225 passed, 13 skipped** (baseline 113 passed, 12 skipped). The new skip is the LibreOffice round trip. Lint is clean on every file I changed.

New files, 113 tests:

- `tests/test_rewrite_validation.py` (58): passage kept out of the system message, random markers that a forged end marker cannot match, preservation rules and spelling lines in the prompt, spelling detection, and each check accepting faithful rewrites and rejecting changed or added citations, numbers, units, maths, references, labels, URLs, DOIs, LaTeX markup and comments, length and model remarks. Also `clean_response`.
- `tests/test_rewrite_recovery.py` (40): retry with the stricter reminder; rejection twice (original kept, not charged, tokens still costed); a model that obeys an injected instruction is rejected; an outage stops the batch; a timeout midway keeps finished passages and charges only them; an exhausted quota is reported as unavailable; each error kind is classified; seven malformed or empty response shapes, retried once, then kept; truncation; overlong passages; credit checked before any request; a missing key fails before any request; usage totals and cost. Six tests run the real SDK (openai 1.88.0) over `httpx.MockTransport`, with the base URL on `.invalid`: rate limits retried, quota not retried, 5xx retried, timeouts retried with growing backoff and then given up, 400 not retried, configured timeout and retries applied, and a whole batch with a rate limit and a timeout midway.
- `tests/test_rewrite_exports.py` (11): unzips the Word file and parses every part. It checks the required parts, content types for every part and relationship targets, then that changes are `w:ins` and `w:del` with author, ISO date and unique ids, `w:delText` only inside deletions, and that accepting every change gives the rewrite and rejecting every change gives the original. It also checks that untouched paragraphs are single plain runs, that Greek, maths symbols, CJK and accented names survive, that illegal characters are removed and that the page is A4. A LibreOffice round trip runs when `soffice` exists, and a check confirms special characters survive in the clean PDF.
- `tests/test_rewrite_charging.py` (4): runs `app.run_rewrite` with a stand-in for Streamlit and a real SQLite ledger. It checks that only checked rewrites are charged, that insufficient credit sends nothing, that an exhausted quota charges nothing and shows the unavailable message, and that a timeout midway charges only finished paragraphs.

Changed: the `FakeClient` in `tests/test_rewrite_and_docx.py` now reads the passage from between the new markers in the user message and records both messages. No assertion was changed, removed or skipped.

## Verified only with fakes

- No OpenAI request was made. Whether gpt-4o follows the prompt, and how often its rewrites fail the checks, is unmeasured. The retry and rejection rates in `UNIT_ECONOMICS.md` are assumptions.
- The quota hook assumes OpenAI's documented error body (`error.code` or `error.type` = `insufficient_quota`), as recorded in the initial audit. I do not know whether OpenAI already sends `x-should-retry` on that response.
- That gpt-4o accepts `max_completion_tokens` with `temperature` follows from the API reference, not from a live call.
- The checks have been tested on constructed examples, not on real manuscripts. False rejections leave paragraphs unrewritten and uncharged, which is safe but should be measured.
- The Word file has not been opened in Word or LibreOffice. LibreOffice is not installed. Microsoft Word.app is in `/Applications` on this Mac, but I did not open it because the brief says Word is not available.

## Outstanding manual actions

1. After OpenAI credit is added, rewrite the sample paper and two or three real papers (plain text and LaTeX). Read the rewrites, and note how often each `failure` code appears.
2. Open a tracked-changes file in Word. Check that Review shows the changes by author "ScholarFix", that Accept All and Reject All give the rewrite and the original, and that Greek letters and symbols display. To make a file: `python3 -c "from feedback.rewrite import RewriteItem; from reports.docx_generator import generate_tracked_changes_docx as g; open('/tmp/scholarfix_tracked.docx','wb').write(g('Test', [RewriteItem('The rate α ≤ 0.05 was measured [3].', 'We measured the rate α ≤ 0.05 [3].')], [True]))"`.
3. Set the Stripe prices; the recommendations are in `docs/UNIT_ECONOMICS.md`. Decide VAT handling for EU customers with an accountant.
4. Before switching `OPENAI_MODEL` to a reasoning model (gpt-5.x), test that it accepts `temperature`; gpt-4o-mini and gpt-4.1-mini need only the model name.

## Requests to the lead

**1. Analytics and usage wiring in `run_rewrite`.** `analytics` does not exist on my branch. With `import analytics` added at the top of `app.py`, make these changes in `run_rewrite`. I have assumed `track(event, **properties)`; adapt the keywords to the platform workstream's signature. No property contains manuscript text or the section name, which can come from a manuscript heading.

In the `except RewriteError as exc:` branch, after `progress.empty()`:

```python
        analytics.track(
            "rewrite_failed", user_email=email, reason=exc.kind, words_needed=needed,
            model=OPENAI_MODEL, latex=latex, amount=amount,
        )
```

In the branch `if not usage.passages_rewritten and set(failures) <= REWRITE_SERVICE_FAILURES:`, before `return`:

```python
        if usage.requests:
            analytics.record_usage(
                email, 0, usage.model, usage.input_tokens, usage.output_tokens,
                usage.cost_micro_usd,
            )
        analytics.track(
            "rewrite_failed", user_email=email, reason=",".join(sorted(set(failures))),
            words_needed=needed, model=usage.model, latex=latex, amount=amount,
            cost_micro_usd=usage.cost_micro_usd,
        )
```

Directly after `remaining = store.charge(email, charged, f"Rewrite: {section}")`:

```python
    analytics.record_usage(
        email, charged, usage.model, usage.input_tokens, usage.output_tokens,
        usage.cost_micro_usd,
    )
    analytics.track(
        "rewrite_ok", user_email=email, words_charged=charged,
        passages_rewritten=usage.passages_rewritten, passages_failed=usage.passages_failed,
        failures=",".join(sorted(set(failures))), requests=usage.requests, model=usage.model,
        latex=latex, amount=amount, cost_micro_usd=usage.cost_micro_usd,
    )
```

Use `charged`, not `usage.words_charged`: it is what the ledger actually took. Usage is recorded in both branches, because rejected attempts cost tokens even when nothing is charged. `usage.requests` counts model requests made by our code, including validation retries. It does not count the SDK's HTTP retries, which are not billed.

**2. Imports.** On merge, move `from config import REWRITE_MAX_WORDS_PER_REQUEST` and `from feedback.rewrite import rewrite_usage, words_needed` from the top of `run_rewrite` into the module's import blocks.

**3. Configuration template.** Add to `.env.example` (and any secrets template), all optional:

```
# AI rewriting
OPENAI_MODEL=gpt-4o
OPENAI_TIMEOUT_SECONDS=60
OPENAI_MAX_RETRIES=2
REWRITE_MAX_WORDS_PER_REQUEST=3000
# Only needed when the model's price changes or the model is not listed in config.py.
# OPENAI_INPUT_USD_PER_MTOK=2.50
# OPENAI_OUTPUT_USD_PER_MTOK=10.00
```

**4. Font for the clean PDF on Streamlit Cloud.** The deployed app may have no Unicode serif font and would fall back to Times. Either add `fonts-dejavu-core` to `packages.txt`, or put `DejaVuSerif.ttf`, `DejaVuSerif-Bold.ttf` and `DejaVuSerif-Italic.ttf` with their licence in `assets/fonts/`, which is searched first.

**5. Copy in `render_improve_step`** (outside my files). The LaTeX caption can now say what the app does. Suggested replacement for its `notes.append(...)` text: "Each rewrite is checked: a paragraph whose citations, numbers, equations or labels would change is kept as written and not charged." The length note could read: f"One rewrite covers {REWRITE_MAX_CHARS:,} characters or {REWRITE_MAX_WORDS_PER_REQUEST:,} words (about six pages); a longer part is rewritten from its beginning."

**6. Merge note.** `reports/pdf_generator.py` gained imports at the top (`importlib.util`, `lru_cache`, `Path`, `pdfmetrics`, `TTFont`) for the clean PDF. That block may conflict if another workstream edited it.
