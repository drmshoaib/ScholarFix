# Changelog

All notable changes to this project will be documented in this file.

## Unreleased

- Rebuilt the pages full width. The landing page has a dark hero with the upload card beside the
  headline, then the examples, the steps and the privacy note as full-width sections. The
  information pages, the legal pages and the workspace use the same header, cards and footer.
- The colours now follow the pen-nib logo: deep indigo and violet in place of blue.
- A problem with an uploaded file is reported inside the upload card.

- Redesigned the landing page: tabs for How it works, Pricing, Questions and About, a centred
  headline, one large upload card, and three example cards that open the sample paper at the
  part they describe. Added the About, How it works, Pricing and Questions pages.
- Redesigned the workspace: a top bar with a new mark, the document name, and a three-step bar
  with full labels. The report opens with a one-line verdict, and the optional checks (BibTeX,
  references online, journal requirements) are cards that open in place.
- Signed-out visitors see an example of a marked-up rewrite before being asked to sign in.
- The download step shows the report and the rewrite as two cards that say what each file holds.
- On phones the upload box is on the first screen, and the counts and steps stay in one row.
- Added a favicon.

- Development mode is now off unless `REDPEN_DEV_MODE=true` is set, so a deployment with no
  configuration requires sign-in instead of sharing one test account.
- Added a pricing section and an example report from the sample paper to the landing page.
- Added a privacy notice and terms of use (drafts with placeholders), footer links and an optional
  `CONTACT_EMAIL`.
- The ledger can use PostgreSQL through `DATABASE_URL`, for hosts whose disk is wiped on restart.
- Fixed the account button being clipped by Streamlit's toolbar.

- Added accounts with a word allowance. Checks and reports stay free without sign-in; a rewrite
  needs an account and uses one word per word rewritten. New accounts get a free allowance.
- Added word packs sold through Stripe Checkout, credited once to the buyer's ledger.
- Replaced the Firebase sign-in, which never worked outside development mode, with Streamlit's
  built-in OpenID Connect sign-in. The Firebase files are in `archive/`.
- Added online reference verification. On request, each reference is looked up in Crossref by DOI
  or by a bibliographic search, and the report flags DOIs that do not exist, references that
  disagree with the published record (title, year, first author) and references not found.
  Only the reference list is sent. Set `CROSSREF_MAILTO` to use Crossref's faster pool.
- Added journal requirement checks: abstract and main-text word limits, a cap on references,
  required sections and citation style, entered by the author or started from an editable profile
  in `assets/journal_profiles.json`.
- Rewrites now cover a whole section, or the whole document up to 20,000 characters per request,
  one paragraph at a time. Sections are detected from the manuscript's headings.
- Each rewritten paragraph can be used or declined, individually or all at once.
- LaTeX uploads are rewritten from the source, with equations, figures and tables left untouched.
- New Word export with the accepted rewrites as tracked changes; LaTeX users also get the revised
  `.tex` and a unified diff.
- Redesigned the app for customers: a landing page with a sample paper and a privacy note,
  then a three-step flow (Report, Improve, Export) in place of the tabs and sidebar.
- Added a prioritised findings report. Citation, clarity and notation findings are ranked as
  "Fix before submitting", "Worth checking" or "Suggestions", with quoted sentences and sections.
- New clarity checks: sentences over 40 words, repeated words, undefined acronyms, long abstracts.
- Sentence splitting no longer breaks on abbreviations, initials or decimals.
- The PDF and Markdown exports now carry the findings report and the document name. The plain-text
  report and the "Quick AI Summary" were removed.
- Rewrite controls use plain wording ("How much should we change?") and the diff marks changes inline.
- Requires Streamlit 1.40 or later; added `.streamlit/config.toml` (25 MB upload limit, minimal toolbar).
- Citation checker now groups citations, reads lists and ranges (`[2, 5-7]`), natbib/biblatex
  commands and author-year forms, and reconciles them with the reference list.
- Added a BibTeX matcher: an optional `.bib` upload reports cited keys that are missing,
  duplicate keys, close-match suggestions and cited entries with missing fields.
- Fixed uploads being re-processed on every Streamlit rerun, which discarded the current rewrite.
- The rewrite now uses the selected section and the "AI depth" temperature; API failures are shown as errors.
- Math and citation checks on LaTeX uploads read the raw source, so `\cite` keys and `$...$` are seen.
- PDF exports are built in memory; no temporary files are left behind.

## 0.1.0 - 2026-05-25

- Added professional README, project metadata, license, citation file, and environment template.
- Standardised the canonical Streamlit entry point as `app.py`.
- Added central configuration for paths, model selection, dev mode, and Firebase credentials.
- Moved legacy prototype files into `archive/`.
- Improved helper modules with type hints, docstrings, safer HTML diff rendering, and cleaner reports.
- Added pytest coverage for text metrics, feedback checks, reporting helpers, configuration, and parser/PDF smoke paths.
- Updated `.gitignore` to keep secrets, local virtual environments, uploads, and generated reports out of version control.
