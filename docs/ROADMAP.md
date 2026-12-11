# ScholarFix roadmap

11 December 2026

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

The product is ahead of the evidence: the main features are built and tested, but no real customer has used it yet. The app runs on Streamlit Community Cloud.

Built and covered by automated tests (113 passing):

- The report: citation and reference checks, BibTeX matching for LaTeX, clarity checks, findings ordered by severity
- Reference verification against Crossref and journal requirement checks
- Section rewrites with paragraph-by-paragraph review and a Word file with tracked changes
- Accounts, a 1,000-word free allowance, word metering and Stripe Checkout for word packs
- The landing page, About, How it works, Pricing and Questions pages, and draft legal pages

Not yet verified: real sign-in, real Stripe payments, PostgreSQL in production, OpenAI rewrites on a funded account, and the Word file opened in Word.

## Roadmap at a glance

| Phase | When | Focus |
| --- | --- | --- |
| 1. Launch properly (current) | 2 to 4 weeks | Secrets, Stripe, legal pages, OpenAI credits |
| 2. Prove demand | 2 to 3 months | 30 to 50 real users; measure use and payment |
| Decision | End of phase 2 | Do users pay and come back? If not, change the offer before building more |
| 3. Deepen checks | Months 3 to 6 | What reviewers flag, with few false positives |
| 4. Change shape | Months 6 to 12 | Saved projects, integrations, teams |

## Phase 1: launch properly (2 to 4 weeks)

The goal is a live site that a stranger can use and pay for without help. Nothing later means much until this is done.

- [ ] Add the sign-in block, `DATABASE_URL`, `STRIPE_SECRET_KEY` and `APP_BASE_URL` to the Streamlit secrets
- [ ] Create the Stripe products and put their Price IDs in `assets/billing_plans.json`
- [ ] Fill in the placeholders in the privacy notice and terms, and have them reviewed
- [ ] Set `CONTACT_EMAIL`
- [ ] Add OpenAI credits
- [ ] Complete one full purchase in Stripe test mode, then one real purchase
- [ ] Open the tracked-changes file in Word and check it
- [ ] Add error monitoring and simple usage counts that store no manuscript text
- [ ] Decide whether to hold the manuscript across sign-in

## Phase 2: prove people want it (2 to 3 months)

The goal is evidence that researchers find the report useful and will pay for rewrites. Recruit 30 to 50 real users from your own network: PhD students, colleagues and co-authors.

| Measure | What it tells you |
| --- | --- |
| Uploads that reach a report | Whether files are read correctly |
| Findings marked useful | Whether the checks are right; needs a "not useful" button on each finding |
| Users who try a rewrite | Whether the paid feature draws interest |
| Users who buy a word pack | Whether anyone pays |
| Users who return with a second manuscript | Whether it becomes a habit |

The largest technical risk is PDF extraction. Two-column journal PDFs give poor text, and poor text gives false findings. Test it on real submissions early.

At the end of the phase, decide. If almost nobody pays or returns, change the offer before building more checks.

## Phase 3: deepen the checks (months 3 to 6)

The goal is to catch more of what a reviewer would flag, while keeping false positives low. Each check should be judged by its false-positive rate on real manuscripts, not by the number of checks.

- Figures, tables and equations that are cited but missing, or numbered out of order
- Notation and terms used inconsistently across sections
- Reference entries formatted inconsistently
- Cited papers that have been retracted, using the retraction data Crossref now carries
- Numbers in the abstract that disagree with the results
- Ready-made profiles for the 20 or so journals the first users submit to

The order should follow what users in phase 2 ask for most.

## Phase 4: change the product's shape (months 6 to 12)

This phase goes ahead only if phase 2 shows demand. It moves ScholarFix from a one-off check to a tool people keep using.

- Optional saved projects with encrypted storage, so a manuscript survives sign-in and versions can be compared
- An Overleaf or Word integration, because that is where people write
- Team and institutional plans for graduate schools and research groups
- A move from Streamlit to a standard web front end and a custom domain

Streamlit's limits show here: the manuscript is lost on sign-in, a custom domain needs extra work, pages are hard for search engines to index, and the hosting branding stays.

## Risks and the next move

| Risk | Effect | Response |
| --- | --- | --- |
| Poor PDF text | False findings lose trust quickly | Test on real PDFs in phase 2; steer users to Word or LaTeX |
| Few people pay | No income to fund phases 3 and 4 | Decide at the end of phase 2; try institutional pilots |
| Rewrite cost and quality | Margins and trust depend on the OpenAI model | Track cost per word; review sample rewrites |
| Privacy concerns | Researchers will not upload unpublished work | Keep files unstored by default; reviewed legal pages |

The next move is phase 1, then real users. More features before that would build further ahead of the evidence.
