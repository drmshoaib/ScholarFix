<!--
Editor notes (removed before the page is shown).

This notice describes the app as built in December 2026. docs/SECURITY_REVIEW.md lists the
evidence for each statement and the matters the owner must confirm. Before launch:

1. Replace every [OWNER: ...] placeholder. They are: operator legal name, address, company
   number, supervisory authority and effective date.
2. Several statements describe the platform workstream's changes, which are not yet merged
   at the time of writing: the accounts, usage, purchases, events and finding-feedback
   tables, account deletion, the sign-in hand-over and its cookie, and Sentry. Check them
   again against the merged code.
3. Statements that depend on findings in docs/SECURITY_REVIEW.md:
   - "Cookies" relies on [browser] gatherUsageStats = false in .streamlit/config.toml (SEC-7,
     fixed). Confirm on the live site that no ajs_anonymous_id cookie is set.
   - "Your manuscript" describes the log and the account history after SEC-13 and SEC-14.
   - "Reference verification": the sentence about nearby text goes once SEC-21 is fixed.
   - The trial record kept after deletion (SEC-11) is described under "How long we keep it"
     and "Deleting your account". It relies on the legitimate interest in preventing abuse
     of the free allowance.
4. "Error reports" applies only if SENTRY_DSN is set in production. Delete that paragraph
   and its line under "Who receives your information" if it is not. If the Stripe webhook
   runs on a host other than Streamlit Community Cloud, add that host to the same list.
5. If the operator has no establishment in the EU but serves people there, take advice on
   whether an EU representative is needed (Article 27 EU GDPR) and add it here.

The contact address comes from CONTACT_EMAIL and is added by the app where {{CONTACT}} appears.
-->

# Privacy notice

Effective from [OWNER: effective date].

This notice explains what ScholarFix does with personal data. ScholarFix is run by [OWNER: operator legal name], [OWNER: operator address], company number [OWNER: company number], which is the controller of the personal data described here.

{{CONTACT}}

## Your manuscript

When you upload a manuscript (PDF, Word or LaTeX) or a BibTeX file, the app extracts its text and holds it in the server's memory for your browser session only. We do not save uploaded files or their text to disk or to a database, and the reports and files you download are made on request and not kept. The text is discarded when you start a new document, or shortly after you close the tab, when the server ends the session.

Signing in takes your browser to Google and back, which starts a new session. So that you do not have to upload the manuscript again, the app keeps the uploaded file in the server's memory for up to 15 minutes under a random key, which a short-lived cookie carries across the sign-in. The file is released as soon as the new session collects it, and it is never written to disk.

The checks in the report run on our server and do not send your text anywhere. Two optional features send part of it to an outside service, and only when you press the button for them; they are described below.

If a file cannot be read, our error log records the file type and the kind of error, but not the file name or its contents. The account history keeps a short description of each rewrite, such as "Rewrite (350 words)", with no text from your manuscript.

Please do not upload personal data about other people, such as identifiable research participants, unless you are allowed to share it with us and, for rewrites, with OpenAI.

## Rewrites

When you ask for a rewrite, the part of the manuscript you chose is sent to OpenAI, in passages of up to 1,500 characters and at most 20,000 characters per request, together with your choices of tone, reader and amount of change. OpenAI returns the rewritten text. We do not send OpenAI your email address or your name.

OpenAI states that it does not use data sent through its API to train its models unless the customer chooses to share it, and that it keeps API inputs and outputs for up to 30 days to detect abuse, unless the law requires it to keep them longer.

## Reference verification

If you ask the app to verify your references, our server looks each one up in Crossref, the registry publishers use for DOIs. For each reference it sends the DOI, or, when there is no DOI, up to 400 characters of the reference as the app read it from your file. A DOI that Crossref does not hold is checked with the DOI resolver at doi.org. Books, theses, preprints and unpublished work are not looked up. Up to 50 references are checked each time you press the button.

When the app cannot find where the reference list ends, the last entry it sends can include the start of the text that follows the list, such as an appendix heading.

The requests come from our server, so Crossref and doi.org see our server's address, not yours.

## Signing in

You need an account only for rewrites. You sign in with Google through Streamlit's built-in sign-in. Google tells the app your email address, whether Google has verified it, your Google account identifier, and, if your Google profile includes them, your name and profile picture address. We do not see your Google password.

The app uses only your email address, to identify your account. The other details stay in a signed cookie in your browser and are not stored by us. Google, as the provider of your Google account, records that you signed in to ScholarFix under its own privacy policy.

## What we keep about your account

For each account we keep:

- your email address, and the dates the account was created and last used;
- a ledger of your word allowance: the free trial, each word pack bought and the words used by each rewrite, each with its date and a short description;
- usage records for each rewrite: the words charged, the AI model used, the number of tokens processed and its cost to us;
- purchase records: the Stripe payment references, the word pack, the amount and currency paid, the payment status, any amount refunded and the words it covered, and their dates.

None of these records holds manuscript text, card details or your password.

## Product statistics and feedback on findings

To learn which parts of the app are used and which findings help, the app records short events, such as "report shown" or "rewrite started", with small counts such as the number of findings. If you mark a finding as useful or not useful, the app records that choice with the type and severity of the finding.

These records are kept in our own database. They are counted without cookies and without any analytics service. They hold no manuscript text and no email address: a signed-in visitor is recorded under a code made from the email address with a secret key (a salted one-way hash), and a visitor who is not signed in under a random code that lasts for one browser session. The records are pseudonymous: we could link a code to an account only by recomputing it from that account's email address.

## Payments

Word packs are paid for through Stripe Checkout, on a page run by Stripe. Your card details go directly to Stripe and never reach ScholarFix. We send Stripe your email address and the word pack you chose; Stripe tells us whether the payment succeeded, and the amount and currency. Stripe processes payment data under its own privacy policy. For some purposes, such as preventing fraud and meeting its legal obligations, Stripe acts as a controller in its own right.

## Error reports

When the app fails, a report of the fault (the type of error and where in our code it happened) may be sent to Sentry, an error-monitoring service. These reports are set up to leave out manuscript text, email addresses and other content you entered.

## Who receives your information

We use these service providers:

- OpenAI, for rewrites you ask for;
- Crossref and the DOI resolver at doi.org, for reference checks you ask for;
- Stripe, for payments;
- Google, for sign-in;
- our hosting provider, Streamlit Community Cloud (Snowflake Inc.), which runs the app and may keep technical logs such as IP addresses and request times;
- the company that hosts our account database;
- Sentry, for error reports.

We do not sell personal data and we do not use it for advertising.

## International transfers

Some of these providers process data outside the UK and the European Economic Area, mainly in the United States. Where that happens we rely on the safeguards in our agreement with the provider, such as the UK International Data Transfer Addendum and the EU Standard Contractual Clauses, or on the provider's certification under the EU-US Data Privacy Framework and its UK Extension.

## How long we keep it

- Manuscript text: only for your browser session, as described above.
- Account records, the word ledger, usage records, and product statistics and feedback recorded under your code: until you delete your account.
- Purchase records: kept for accounting and tax purposes after you delete your account, with your email address replaced by the pseudonymous code described above.
- A record that an email address has had the free trial: kept after you delete your account, as the pseudonymous code described above with the date, so that the trial is given only once.
- Product statistics recorded under a random session code: kept as statistics, since they cannot be linked to you.
- Hosting and error logs: for the periods set by those providers.

## Deleting your account

You can delete your account from the account menu in the app. This deletes your account record, word ledger, usage records, pending payments and the product statistics and feedback recorded under your code. Purchase records, and the record that the free trial has been given, are kept as described above, without your email address. Any unused words are lost when the account is deleted, and a new account with the same email address does not receive the free trial again.

## Our legal bases

Under the UK GDPR and the EU GDPR we rely on these legal bases:

- Contract: to run the checks, rewrites and reference lookups you ask for, to keep your account and word allowance, and to take payment.
- Legal obligation: to keep purchase records for accounting and tax.
- Legitimate interests: to keep the service secure and working, to prevent abuse of the free allowance, and to understand from pseudonymous statistics and feedback which features help users. You can object to this use; see below.

## Your rights

You have the right to ask for a copy of your personal data, to have it corrected or deleted, to restrict or object to its use, and to receive the data you gave us in a portable form. You can delete your account yourself in the app. For any other request, use the contact details above. We do not make decisions about you by automated means that have legal or similarly significant effects.

You can also complain to [OWNER: supervisory authority].

## Cookies and similar storage

ScholarFix uses only cookies that the app needs to work:

- a security cookie set by Streamlit to protect forms from cross-site requests;
- when you sign in, two signed cookies set by Streamlit that keep you signed in. They hold the details Google returned and the sign-in tokens, cannot be read by scripts on the page, and are removed when you sign out;
- when you sign in with a manuscript open, a cookie holding the random key described under "Your manuscript". It expires after 15 minutes and is cleared as soon as the manuscript is reopened.

We do not use advertising cookies or third-party analytics cookies. The product statistics described above use no cookies. Google and Stripe set their own cookies on their own pages when you sign in or pay.

## Changes to this notice

If we change how the app handles personal data, we will update this notice and its effective date.
