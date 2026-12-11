<!--
DRAFT: needs legal review before launch. Placeholders to fill in:
- [OPERATOR NAME]: the person or company that runs ScholarFix and is the data controller.
- [OPERATOR ADDRESS]: the controller's postal address.
- [LEDGER RETENTION PERIOD]: how long account records are kept after the last activity.
- [GOVERNING LAW / SUPERVISORY AUTHORITY]: the data-protection law that applies and the
  regulator a customer may complain to.
- [EFFECTIVE DATE]: the date this notice takes effect.
The contact address comes from CONTACT_EMAIL and is added by the app where {{CONTACT}} appears.
-->

# Privacy notice

Effective from [EFFECTIVE DATE].

This notice explains what ScholarFix does with the information you give it. ScholarFix is run by [OPERATOR NAME], [OPERATOR ADDRESS], which is the data controller for the personal data described here.

{{CONTACT}}

## Your manuscript

When you upload a manuscript (PDF, Word or LaTeX) or a BibTeX file, the app extracts its text and keeps it in memory for your browser session only. We do not save uploaded files or their text to disk or to a database. The text is discarded when the session ends, for example when you close the tab or upload another manuscript. If a file cannot be read, our error log records its file name, though not its contents.

The checks in the report (citations, mathematical notation, journal requirements and similar) run on our server. They do not send your text anywhere.

Reports and rewritten files you download are created on request and sent to your browser. We do not keep copies.

## Rewrites

When you ask for a rewrite, the part of the manuscript you chose is sent to OpenAI, which returns the rewritten text. One rewrite covers at most 20,000 characters, sent in several shorter passages. Nothing is sent to OpenAI unless you ask for a rewrite. OpenAI handles this text under its own API terms and privacy policy.

## Reference verification

If you ask the app to verify your references, it looks each one up in Crossref, the registry publishers use for DOIs. For each reference it sends the DOI, or the reference text when there is no DOI. A DOI that Crossref does not hold is checked with the DOI Foundation's resolver at doi.org. The rest of your manuscript is not sent. Verification runs only when you press the button.

## Signing in

Rewrites need an account. You sign in through an OpenID Connect provider, such as Google, using Streamlit's built-in sign-in. The provider tells us your email address, which we use to identify your account. We do not see or store your password. The app sets a cookie in your browser to keep you signed in.

## Your account record

For each account we keep a ledger that holds:

- your email address;
- each change to your word allowance (the free trial, each word pack bought and the words used by each rewrite), with its date and a short description such as "Rewrite: Introduction";
- a reference to each payment session you start, with the word pack chosen and its date.

The ledger holds no manuscript text and no card details. We keep it for [LEDGER RETENTION PERIOD], so that your remaining allowance and purchase history stay available.

## Payments

Word packs are paid for through Stripe Checkout, on a page run by Stripe. Your card details go directly to Stripe and never reach ScholarFix. We send Stripe your email address and the word pack you chose, and Stripe tells us whether the payment succeeded. Stripe handles payment data under its own privacy policy.

## Hosting

The app runs on our hosting provider's servers (currently Streamlit Community Cloud). The provider may keep technical logs, such as IP addresses and request times, to operate its service.

## Why we use this information

We use your email address and ledger to provide the service you asked for: to keep track of your word allowance, to credit payments and to answer questions about your account. We send your text to OpenAI and your references to Crossref only to carry out the rewrite or verification you requested. We do not sell your information or use it for advertising.

## Your rights

Depending on where you live, you may have the right to ask for a copy of your personal data, to have it corrected or deleted, or to object to how it is used. To make a request, use the contact details above. You may also complain to [GOVERNING LAW / SUPERVISORY AUTHORITY].

## Changes to this notice

If we change how the app handles your information, we will update this notice and its effective date.
