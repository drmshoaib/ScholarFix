# Unit economics of AI rewriting

12 December 2026. Prices change; check the sources before setting or changing a price.

A rewrite is charged at one word of allowance for each word of the original passage that was rewritten and passed the checks. Failed and rejected passages are not charged. The app reserves the words a request could use before it calls OpenAI (so two tabs cannot overspend one balance), then returns those of failed or rejected passages as one credit; a request is capped at `REWRITE_MAX_WORDS_PER_REQUEST` (3,000) words. Words are counted by splitting on whitespace, so in LaTeX a command such as `\cite{smith2020}` counts as one word, but a passage is never charged less than one word per 10 characters (`words_to_charge` in feedback/rewrite.py, SEC-6), so text with few spaces pays for its length. Ordinary prose averages about six characters a word and is unaffected. The free trial is 1,000 words per new account (`FREE_TRIAL_WORDS`). The packs in `assets/billing_plans.json` are 10,000 and 50,000 words; their prices live in Stripe and are not yet set.

## Sources

| Figure | Value | Source, date read |
| --- | --- | --- |
| gpt-4o, per million tokens | $2.50 input, $10.00 output | https://developers.openai.com/api/docs/pricing (redirected from platform.openai.com/docs/pricing), 11 Dec 2026 |
| gpt-4.1 | $2.00 input, $8.00 output | as above |
| gpt-4.1-mini | $0.40 input, $1.60 output | as above |
| gpt-4o-mini | $0.15 input, $0.60 output | as above |
| Stripe, standard UK cards | 1.5% + £0.20 | https://stripe.com/gb/pricing, 11 Dec 2026 |
| Stripe, EU cards | 2.5% + £0.20 | as above |
| Stripe, international cards | 3.15% + £0.20, plus 2% if currency conversion is needed | https://stripe.com/gb/pricing/local-payment-methods, 12 Dec 2026 |
| Stripe Checkout | no separate fee | https://stripe.com/gb/pricing, 11 Dec 2026 |
| Stripe Tax Basic | 0.5% per transaction | as above |
| UK standard VAT rate | 20% | https://www.gov.uk/vat-rates, 12 Dec 2026 |
| UK VAT registration threshold | £90,000 taxable turnover in the last 12 months | https://www.gov.uk/vat-registration/when-to-register, 12 Dec 2026 |
| Exchange rate | £1 = $1.2957 | ECB euro reference rates for 11 Dec 2026 (USD 1.0820, GBP 0.83505), https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html |

All prices are the standard tier. The pricing page did not mark any of the four models as deprecated. gpt-4o-mini and gpt-4.1-mini accept the same request options as gpt-4o (including `temperature`), so either can be tried by setting `OPENAI_MODEL`; `config.py` then picks up its price. Newer reasoning models on the same page (the gpt-5.x family) were not costed: they may reject a custom `temperature`, and that needs testing before a switch.

## Tokens per 1,000 rewritten words

Measured with tiktoken 0.14.0 (`o200k_base`, the encoding of gpt-4o, gpt-4o-mini and the gpt-4.1 family) on the exact messages built by `feedback.ai_suggestions.build_messages`, with the "Moderate" setting, the detected spelling and, for LaTeX, the LaTeX instruction. Chat formatting adds 3 tokens per message and 3 to start the reply, as in OpenAI's cookbook. tiktoken ran in a throwaway virtual environment outside the repository.

Two samples were used: 616 words of plain academic prose written for the measurement (7 paragraphs, 88 words each on average, with citations, numbers and a URL), and the 318 rewritable words of `assets/sample_manuscript.tex` (8 passages, 40 words each).

| Measure | Plain text | LaTeX |
| --- | --- | --- |
| Tokens per word of manuscript | 1.26 | 1.59 |
| System prompt | 328 to 334 tokens | 362 to 366 tokens |
| Fixed cost of one request (prompt, markers, formatting) | about 360 tokens | about 394 tokens |
| Extra input for a retry with the stricter reminder | about 76 tokens | about 76 tokens |
| Input tokens per 1,000 words, as measured | 5,351 | 11,491 |
| Output tokens per 1,000 words | 1,258 | 1,588 |

Output is assumed to be as long as the passage; the checks reject rewrites outside half to one and a half times the original length plus 10 words. The prompt is sent once per passage, so short passages cost more per word: for plain text on gpt-4o, a passage of 40 words costs $0.038 per 1,000 words, 88 words $0.026, 120 words $0.023 and 200 words $0.020. The prompts are under 1,024 tokens, so OpenAI's automatic prompt caching does not apply.

## Cost per 1,000 charged words

Three cases, with retries and rejections included. A retried passage costs a second request. A passage rejected twice costs two requests and is not charged, so its cost falls on the words that are.

- A, typical: text from Word or PDF, 120-word paragraphs, 10% of passages retried, 2% rejected twice.
- B, LaTeX: 40-word passages, 25% retried, 5% rejected twice.
- C, poor: LaTeX, 40-word passages, 50% retried, 15% rejected twice.

| Model | A | B | C |
| --- | --- | --- | --- |
| Tokens (input / output) | 4,844 / 1,412 | 15,550 / 2,089 | 21,302 / 2,802 |
| gpt-4o | $0.026 (£0.020) | $0.060 (£0.046) | $0.081 (£0.063) |
| gpt-4.1 | $0.021 (£0.016) | $0.048 (£0.037) | $0.065 (£0.050) |
| gpt-4.1-mini | $0.004 (£0.003) | $0.010 (£0.007) | $0.013 (£0.010) |
| gpt-4o-mini | $0.002 (£0.001) | $0.004 (£0.003) | $0.005 (£0.004) |

On gpt-4o a full 10,000-word pack costs £0.20 in case A and £0.63 in case C; a 50,000-word pack costs £1.01 and £3.14. The retry and rejection rates are assumptions until real rewrites are measured. `feedback.rewrite.rewrite_usage` records the actual tokens and cost of every rewrite, so these figures can be replaced with measured ones after launch.

Two costs are not modelled. The SDK's retries after a 429 or a server error are not billed, but a request that times out on our side may still have been processed and billed by OpenAI. A customer who buys a pack and does not use it all costs less than shown.

## Recommended prices

These are recommendations, not decisions.

- 10,000 words: £9, about one long paper.
- 50,000 words: £29, about a thesis, at roughly a third less per word.

Both are VAT-inclusive prices. The rewrite cost is small at any price in the table below, so the price should be set by what researchers will pay and by the checks' quality, and the model should be chosen on rewrite quality and on how often its rewrites pass the checks. Cheaper models save at most about £0.60 on a 10,000-word pack.

## Gross margin per pack

Gross margin here is (price net of VAT − Stripe fee − OpenAI cost) / price net of VAT, assuming the whole pack is used. Assumptions: the price is VAT-inclusive and the seller is VAT-registered (the lower margin case), a standard UK card, and no Stripe Tax fee.

| Pack and price | Net of VAT | Stripe | gpt-4o, A | gpt-4o, C | gpt-4.1-mini, C | gpt-4o-mini, C |
| --- | --- | --- | --- | --- | --- | --- |
| 10,000 words, £5 | £4.17 | £0.28 | £3.69 (89%) | £3.26 (78%) | £3.79 (91%) | £3.85 (92%) |
| 10,000 words, £9 | £7.50 | £0.34 | £6.96 (93%) | £6.54 (87%) | £7.06 (94%) | £7.13 (95%) |
| 10,000 words, £12 | £10.00 | £0.38 | £9.42 (94%) | £8.99 (90%) | £9.52 (95%) | £9.58 (96%) |
| 10,000 words, £15 | £12.50 | £0.42 | £11.87 (95%) | £11.45 (92%) | £11.97 (96%) | £12.04 (96%) |
| 50,000 words, £19 | £15.83 | £0.48 | £14.34 (91%) | £12.21 (77%) | £14.85 (94%) | £15.16 (96%) |
| 50,000 words, £29 | £24.17 | £0.64 | £22.52 (93%) | £20.40 (84%) | £23.03 (95%) | £23.34 (97%) |
| 50,000 words, £39 | £32.50 | £0.78 | £30.70 (94%) | £28.58 (88%) | £31.21 (96%) | £31.53 (97%) |
| 50,000 words, £49 | £40.83 | £0.94 | £38.89 (95%) | £36.76 (90%) | £39.40 (96%) | £39.71 (97%) |

For the recommended prices in the poor case on gpt-4o, with Stripe Tax Basic added:

| Pack | Card | VAT-registered | Not registered |
| --- | --- | --- | --- |
| 10,000 words, £9 | UK | £6.49 (87%) | £7.99 (89%) |
| 10,000 words, £9 | EU | £6.40 (85%) | £7.90 (88%) |
| 10,000 words, £9 | International, with conversion | £6.16 (82%) | £7.66 (85%) |
| 50,000 words, £29 | UK | £20.25 (84%) | £25.08 (86%) |
| 50,000 words, £29 | EU | £19.96 (83%) | £24.79 (85%) |
| 50,000 words, £29 | International, with conversion | £19.19 (79%) | £24.03 (83%) |

These are gross margins. Hosting, the database, error monitoring, accountancy, refunds and disputes are not included.

## VAT

Assumptions, to be confirmed with an accountant:

- Below £90,000 of taxable turnover in 12 months, UK VAT registration is voluntary. If the business is not registered, it charges no UK VAT and keeps the whole price.
- Once registered, digital services sold to UK consumers carry UK VAT at 20%, so a VAT-inclusive price of £9 brings in £7.50.
- Digital services sold to consumers in the EU are taxed where the consumer lives. HMRC's guidance (https://www.gov.uk/guidance/the-vat-rules-if-you-supply-digital-services-to-private-consumers, last updated 28 March 2022, read 12 December 2026) says a UK business must register in each member state where it sells, or use the EU's non-Union scheme, and gives no threshold for these sales. Selling to EU customers therefore brings an EU VAT obligation from the first sale. The options are to register for the EU scheme, to use Stripe Tax to calculate the tax (0.5% per transaction on Tax Basic), or to sell only to UK customers at first.

## Free trial

A new account gets 1,000 words. If it uses them all, the OpenAI cost is £0.020 in case A and £0.063 in case C on gpt-4o, or £0.010 or less on the two mini models. A trial that is never used costs nothing, and the checks themselves make no OpenAI calls. On gpt-4o, 1,000 sign-ups that each use the whole trial cost about £20 to £63. The profit on one £9 pack (£6.49 in the poor case) covers the trial cost of about 100 accounts in case C, or about 320 in case A. The trial is granted once per email address, and the record survives account deletion (`trial_grants`, keyed by a salted hash), so deleting and re-registering does not give a second trial. It does not stop one person using several Google accounts, and there is no daily cap on new trials across the service.
