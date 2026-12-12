# Workstream B: manuscripts, citations and integrity checks

Branch `worktree-agent-a94b8e54bbdd5519b`. The aim was fewer wrong findings: a check that is unsure now says so, at a lower severity, or stays silent.

## What changed and why

### Reading the file

PDF extraction (`parsers/pdf_parser.py`) was rewritten on PyMuPDF's span data. Two-column pages are read column by column; full-width blocks (title, abstract, wide figures) stay in place between them. Running heads, footers, page numbers and rotated margin stamps are removed when they sit in the top or bottom 8% of the page and repeat on at least 40% of pages. Words hyphenated across lines are rejoined unless the hyphenated form occurs elsewhere in the document. Ligatures, non-breaking and zero-width spaces and soft hyphens are normalised in `parsers/text_cleanup.py`. Superscript numbers are kept as Unicode superscripts (`¹²`), so superscript citations, exponents and units survive.

Word extraction (`parsers/docx_parser.py`) now walks the document XML. It reads tables (cells joined by ` | `), footnotes and endnotes (after the paragraph that cites them), text boxes, content controls and superscripts. Equations become `[equation]`, deleted tracked text is skipped, and manual line breaks are kept. Paragraphs are separated by a blank line, where before they were separated by a single newline.

LaTeX extraction (`parsers/tex_parser.py`) now strips comments and `\iffalse` blocks, expands simple macros without arguments, writes siunitx quantities as text, labels appendix sections "Appendix A: …", moves `thebibliography` to the end under a "References" heading and turns the `abstract` environment into an "Abstract" section. It reports `\input`/`\include` files that were not uploaded, decodes non-UTF-8 files as cp1252 and flags them, and falls back to a regex conversion if pylatexenc fails (for example on deep nesting). `\maketitle` no longer prints today's date.

`parsers/quality.py` rates every extraction good, fair or poor, with reasons: image-only (scanned) pages, sparse text, uncertain column order, encoding damage, lost ligatures, letter-spaced text, a high share of single letters, missing LaTeX inputs and decoding problems. `extract_document(name, data)` still returns `(raw_text, check_text)`. The new `extract_document_with_quality(name, data)` returns a named tuple with `raw_text`, `check_text`, `quality` and `source_kind`.

### Citations

`feedback/citation_checker.py` reads numeric citations in brackets (`[1]`, `[1,3]`, `[1–5]`, `[1-5]`) and, when the reference list is numbered and bracket citations are absent, superscript numbers. Intervals such as `x ∈ [0, 1]` or "in the range [3, 5]" are not citations. Author-year citations cover one, two and "et al." authors, year suffixes (`2020a, b`), "n.d.", "in press", square brackets, narrative forms ("Smith (2020) showed"), possessives, particles (van, de, Ó, Mac…) and non-ASCII names; names are compared after removing accents, here and against .bib entries (`bibtex/bib_matcher.py` now decodes LaTeX accents). A capitalised word before a year ("March (2020)", "Census (2021)", "COVID-19 (2020)") is not taken as an author. A single-name narrative citation with no cue such as "by" or "showed" is reported at medium severity with the words "these may not be citations". Each issue carries a confidence, and `Finding` has a `confidence` field (`high` by default).

Appendices, supplementary material and figure legends placed after the reference list are now treated as body text, not as references.

### Integrity checks

New modules `feedback/figure_checker.py`, `feedback/reference_integrity.py`, `feedback/spelling_checker.py` and the aggregator `feedback/integrity.py`. Retractions are in `feedback/reference_checker.py`, because they use the Crossref records that the online reference check already fetches. `build_findings` runs the integrity checks when it is given the new keyword arguments `check_text` and `source_kind`; without them it behaves as before.

When `build_findings` is given an extraction rating of fair or poor, high findings become medium with a note that the text was not read cleanly, confidence is lowered, and a finding in the category "Reading the file" explains the problem and recommends the Word or LaTeX version. With a poor rating, medium clarity findings become low and the plain-text figure checks are skipped.

Abstract and results numerical consistency (item i of the brief) was not implemented. Numbers in an abstract are routinely rounded, converted to percentages or units, or derived from several results, so plain matching would report many differences that are not errors. I could not find a rule that separates real inconsistencies from these at a useful false-positive rate.

### Journal requirements

The typical research and review profiles no longer require a "Conclusion" heading: many journals close with the Discussion. Headings are recognised in more forms ("1 | INTRODUCTION", "Data and Methods", "Summary and conclusions", "Code and data availability", "Open Research", "Competing financial interests"), and a funding statement inside the acknowledgements counts. Words are counted as a word processor counts them (numbers included). The main-text count excludes material after the reference list. A count no more than 5% over a limit is medium, with a note that tools count differently. The abstract now ends at any numbered heading, so a first section with an unusual title is no longer counted as part of a 3,000-word "abstract".

### Other fixes found on the way

The repeated-word check computed a location for every repetition by searching the whole text, which was quadratic and also gave the location of the first occurrence. Several other scans (e-mail addresses in the acronym check, word counting, figure mentions on very long lines) were quadratic on text extracted without line breaks. All are now linear; the worst pathological input tested takes under 3 s across the three source types.

## Checks

| Check | Purpose | Severity | Confidence handling | Known false-positive cases |
|---|---|---|---|---|
| Extraction quality | Say when the text was not read cleanly | Medium | Fair lowers other findings to medium confidence, poor to low | Very equation-heavy text can be rated fair |
| Numeric citations: missing, uncited, gaps | Match citations to the numbered list | High, medium, medium | Superscript citations: medium confidence, severity one step lower | A list whose numbers were lost in PDF extraction; footnote markers read as superscript citations |
| Author-year citations without an entry | Match citations to the list or .bib | High when clearly a citation, otherwise medium | Unclear forms marked "may not be citations" | Organisations abbreviated in the text but spelt out in the list ("WHO" against "World Health Organization"); transliterated names |
| Mixed citation styles | Spot a manuscript mixing numeric and author-year | Medium | Needs at least three distinct citations of each kind | Data sets deliberately cited by number |
| Figure, table or equation referred to without a caption | Catch references to items that do not exist | Medium | High confidence for a gap in Word captions, medium otherwise; skipped when more than five are missing or captions are too few | Captions drawn inside images (PDF); equations numbered by section |
| Caption gaps and repeated caption numbers | Catch skipped or duplicated numbering | Medium | High confidence for Word, medium for PDF | A caption split across pages and repeated without "continued" |
| Figures and tables never referred to | Journals require every figure to be cited | Medium for Word, low for PDF | Medium confidence | Figures referred to only as "the map above" |
| LaTeX reference to an undefined label | LaTeX would print "??" | High | Medium when inputs are missing, labels are built by macros or `\externaldocument` is used | Labels defined by unusual packages |
| LaTeX label defined twice | References go to the wrong item | High | | Labels inside `\if` branches other than `\iffalse` |
| LaTeX float never referred to | As above, for LaTeX | Medium | Not reported when inputs are missing | Floats referred to by a custom command whose argument is not the label |
| Malformed DOI | A DOI that cannot resolve | Medium; a .bib `doi` field with a URL prefix is low | High confidence for Word, LaTeX and .bib, medium for PDF | A PDF line break inside a DOI at an unusual point |
| Duplicate references | The same work listed twice | High for the same DOI and similar text or identical text; medium for near-duplicates and for different works sharing a DOI | Medium confidence for the medium cases | A preprint and its published version cited on purpose; book chapters cited with the book's DOI (reported at medium) |
| Duplicate .bib entries | Same work under two cited keys | High for the same DOI, medium for the same title and year | | |
| Reference formatting | Author order or DOI form that differs from the rest | Low | Needs eight classified entries and an 80% majority | Corporate authors; names with particles |
| Spelling consistency | -ise/-ize, -yse/-yze, British/American, "data set"/"dataset" | Low | Only lower-case words in the body, from a fixed list | A quoted title using the other spelling |
| Undefined acronyms | Acronyms used without a definition | Low | Medium confidence | Chemical symbols, gene names, field-standard abbreviations |
| Retracted references | Cited work retracted or withdrawn | High; expression of concern or partial retraction medium; corrections ignored | Only for a reference's own DOI or a search match agreeing on title, year and first author; notices are never taken as the work | Crossref data that lags behind a retraction (a missed finding, not a false one) |
| Journal limits and sections | Compare with the author's requirements | High; medium within 5% of a word limit | Medium confidence near the limit | Headings with unusual names; "typical" profiles that do not match the journal |

### False positives measured on synthetic fixtures

All fixtures in `tests/fixtures/` are invented. Each has known problems and distractors, and the tests assert that exactly the known problems are reported.

- `author_year_manuscript.txt`: 20 distinct author-year citations, including Müller, Ó Briain, García, van Dijk and Łukasiewicz, and six distractors. One deliberate missing entry is found; no false positives.
- `numeric_manuscript.txt`: missing [21], uncited [19] and a numbering gap at [18] are found; intervals and numbered steps in an appendix after the references are not counted. No false positives.
- `superscript_manuscript.txt`: 12 superscript citations and one missing entry (reported at medium); km², m s⁻¹, 10⁻³, R², σ² and Ca²⁺ are not taken as citations.
- `figures_manuscript.txt`: six deliberate problems found; figures in other works ("Fig. 5 of Smith et al."), supplementary figures and a list of figures are ignored.
- `latex_manuscript/`: seven deliberate problems found (undefined reference, duplicate label, uncited figure, malformed DOI, duplicate DOI under two keys, DOI with URL prefix, mixed spelling); nothing else.
- The shipped sample manuscript gives the same five findings as before.

## Tests

New files: `tests/test_extraction.py` (26), `tests/test_citation_styles.py` (41), `tests/test_integrity_checks.py` (36), `tests/test_findings_quality.py` (19), `tests/test_retractions.py` (11), `tests/test_edge_cases.py` (19), and five new tests in `tests/test_reference_and_journal_checks.py`. `tests/synthetic_docs.py` builds the two-column PDF (reportlab), a scanned-like image-only PDF, a Word file with equations, footnotes, tables and tracked deletions, and a 60-page manuscript. The I001 lint error in `tests/test_parsers_optional.py` is fixed.

Final run: 270 passed, 12 skipped (baseline 113 passed, 12 skipped). No existing test was removed, skipped or changed. Ruff is clean apart from the six known E402 errors in `scripts/benchmark.py`.

All tests are offline. Crossref is replaced by a stand-in. I made four live Crossref requests, with a generic User-Agent and no manuscript text, to confirm the field names: three well-known retracted papers by DOI and one title search with `select=…,updated-by,update-to`. They confirmed that retractions appear in `updated-by` with `type`, `source` (`publisher` or `retraction-watch`), `DOI` and `updated`; that notices carry `update-to`; that some titles begin "RETRACTED:"; and that `relation` carries no retraction information.

### Timing

Whole offline pipeline (extraction, citations, mathematics, journal measurements, findings and integrity checks) on a synthetic 60-page manuscript of 31,660 words, on the development Mac (best of three runs for PDF and Word, one run for LaTeX):

| Input | Extraction | Checks | Total |
|---|---|---|---|
| PDF | 0.26 s | 0.31 s | 0.57 s |
| Word | 0.07 s | 0.32 s | 0.39 s |
| LaTeX | 0.89 s | 0.27 s | 1.16 s |

The test asserts under 30 s per input so that slow CI machines do not fail it.

## Requests to the lead

All in `app.py` unless stated. Nothing below is required for the branch to work; without it the app behaves as before, apart from the behaviour changes listed at the end.

1. Imports. Add:

   ```python
   from feedback.findings import CONFIDENCE_LABELS
   from parsers import extract_document_with_quality
   from parsers.quality import ExtractionQuality
   ```

2. Session defaults (the dictionary at about line 143). Add `"extraction_quality": None,` and `"source_kind": "",`.

3. `load_document`. Replace the extraction call and store the rating:

   ```python
   try:
       document = extract_document_with_quality(name, data)
   except Exception:
       ...  # unchanged
   raw_text, check_text = document.raw_text.strip(), document.check_text
   ```

   and, next to `st.session_state.check_text = check_text`:

   ```python
   st.session_state.extraction_quality = document.quality.to_dict()
   st.session_state.source_kind = document.source_kind
   ```

   Clear both in `reset_document`.

4. `refresh_findings`. Pass the rating and the integrity inputs to `build_findings`:

   ```python
   stored_quality = state.get("extraction_quality")
   state.findings = build_findings(
       state.raw_text,
       report,
       state.math_issues,
       extra=extra,
       check_abstract_length=not (state.journal_requirements and requirements.abstract_words),
       quality=ExtractionQuality.from_dict(stored_quality) if stored_quality else None,
       check_text=state.check_text,
       source_kind=state.get("source_kind") or None,
       bib_text=state.bib_text,
   )
   ```

5. `sample_report` (about line 591). Use the same path so the sample shows what customers will see:

   ```python
   document = extract_document_with_quality(SAMPLE_PATH.name, SAMPLE_PATH.read_bytes())
   report = analyse_citations(document.check_text, "")
   return build_findings(
       document.raw_text.strip(),
       report,
       check_math_definitions(document.check_text),
       quality=document.quality,
       check_text=document.check_text,
       source_kind=document.source_kind,
   )
   ```

   I checked: the sample's findings do not change.

6. `render_finding` (about line 964). Show the confidence when it is not high, after the category span:

   ```python
   if finding.confidence != "high":
       parts.append(
           f'<div class="finding-confidence">{escape(CONFIDENCE_LABELS[finding.confidence])}</div>'
       )
   ```

   with a muted style for `.finding-confidence` in the app CSS. The PDF and Word reports in `reports/` could print the same label; that is for whoever owns `reports/`.

7. Report step, just before the expander "See the text we read from your document" (about line 1257). Show the rating when it is not good:

   ```python
   stored_quality = st.session_state.get("extraction_quality")
   if stored_quality and stored_quality["level"] != "good":
       quality = ExtractionQuality.from_dict(stored_quality)
       st.warning(" ".join([quality.summary(), *quality.reasons]))
   ```

   The findings list already starts with a "Reading the file" finding in that case; the warning puts the same message next to the extracted text.

8. The existing "We found no text" warning in `load_document` stays as it is: an image-only PDF still has no text and stops there.

9. For the owner of `feedback/rewrite.py` and the Word export: Word text now contains `[equation]` where an equation was, and paragraphs are separated by blank lines, so `split_paragraphs` gives one passage per Word paragraph. A rewrite must keep each `[equation]` token unchanged, or such passages should be excluded from rewriting. If the tracked-changes export matches passages against `paragraph.text` from python-docx, which omits equations, passages containing `[equation]` will not match and need the same treatment.

### Behaviour changes to be aware of

- Word text: blank lines between paragraphs (previously single newlines), `[equation]` placeholders, footnotes and table text included.
- LaTeX text: the abstract appears under an "Abstract" heading, the bibliography is moved to the end under "References", siunitx quantities are written out, and no date is printed when `\date` is absent.
- `split_reference_list` returns appendices and legends after the references as part of the body.
- The mixed-citation-style issue needs three distinct citations of each kind (previously two) and is medium confidence.
- `reference_findings` adds one summary line about the retraction check when any reference was found in Crossref.
- Journal checks: the typical profiles no longer require "Conclusion"; word counts include numbers; text after the references is excluded from the main-text count; within 5% over a word limit is medium.
- The repeated-word finding counts every repetition in its title and gives the section of each quoted repetition.
