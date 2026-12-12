# What the analytics package records

ScholarFix counts how the product is used in its own database. It sets no cookie, loads no
third-party script and sends nothing to an analytics provider. The privacy notice in
`assets/legal/` should describe the four tables below; this file is the technical record for
whoever writes it.

`events` holds one row per allow-listed event (`ALLOWED_EVENTS` in `__init__.py`): the event
name, a pseudonym for a signed-in user, a random id for the visit, a UTC timestamp and a few
properties. The pseudonym is an HMAC-SHA256 of the normalised email keyed with
`ANALYTICS_SALT`, cut to 32 hex characters. Without the salt it cannot be turned back into an
email, and with it, it can only be confirmed for an email already known. The visit id is
random, lives in the server-side Streamlit session and ends with it; it links the events of
one visit and nothing else. Properties are filtered twice: only names in `NUMERIC_PROPS` and
`TOKEN_PROPS` are kept, and only values that are small numbers or single tokens from a fixed
vocabulary (file type, severity, plan id, model name and so on). Free text cannot pass the
filter, so manuscript text, filenames, finding wording and email addresses are never stored.

`finding_feedback` holds a reader's "useful / not useful" answer for a finding: a key the app
computes as a hash of the check and position (never the finding text), the check's category
label (at most three words), its severity, the answer, and the same pseudonym or visit id.

`usage` holds the cost of each rewrite for accounting: the email, words charged, the model,
token counts and the cost in millionths of a US dollar. It holds the email because it is
part of the account's billing record.

`purchases` holds one row per Stripe Checkout Session: the email, plan, words, amount,
currency, status and dates.

## Deletion and retention

"Delete my account" removes the account row, the word ledger, pending checkouts and `usage`
rows for the email, and the `events` and `finding_feedback` rows carrying the user's
pseudonym. Rows recorded before sign-in under a visit id are not linked to the user and stay.
Purchase rows are kept, with the email replaced by `deleted:` and the pseudonym, because sales
records must be kept for tax purposes; in the UK, HMRC asks sole traders to keep business
records for at least five years after the 31 January submission deadline of the tax year,
and companies for six years from the end of the financial year. The legal review should
confirm the period that applies and state it in the privacy notice.

Nothing is deleted automatically yet. Until a retention period is chosen for `events` and
`finding_feedback`, the owner can prune them by hand, for example:

```sql
DELETE FROM events WHERE created_at < '2026-01-01 00:00:00';
DELETE FROM finding_feedback WHERE created_at < '2026-01-01 00:00:00';
```

A deleted user who signs in again with the same Google account gets a new, empty account but
no second free trial. `trial_grants` (migration 3) holds the same pseudonym and the date of
each trial, and deletion keeps it (SEC-11). It holds no email address. Changing
`ANALYTICS_SALT` changes every pseudonym, so earlier grants would no longer match; keep the
salt fixed.
