# Cross-sell targeting and A/B test memo (Berka / PKDD'99)

To: Product and Growth Lead | From: Data Analytics | Date: 2026-12-14  
Subject: Next-best-service offer targeting, credit guardrails, and A/B test proposal (Berka 1993 to 1998, digital-wallet analogue)

## Decision summary

Target `Segment A` (`breadth_90d >= 3` and `credit_months_90d >= 3` without day-90 distress; `n = 651`, `15.14%` of `4,299` landmark accounts, operationalizing the `breadth_90d >= 3` signal) on day 91 with a single primary treatment: a pre-screened loan invitation subject to offer-time `Segment D` distress checks and credit underwriting. Route accounts that decline credit or fail underwriting to a fee-waived payment card fallback (zero principal-loss exposure). Separately, test a `SIPO` bill-autopay onboarding prompt on `Segment E` (`n = 3,359`) aimed at accelerating organic month-5 bill-payment setup into days 91 to 120.

## Target segment, offer trade-off, and exclusion rule

`Segment A` averages `9.27` active months (`6,032 / 651`) in days 91 to 365 with `0 / 651` (`0.00%`) 180-day dormancy, and `195 / 651 = 29.95%` adopt a loan or card within 365 days (`95% CI 26.56%` to `33.58%`), a `2.09x` descriptive lift over the `617 / 4,299 = 14.35%` base rate (`outputs/04_landmark90_by_segment.csv`).

| Segment | Accounts (`n`) | 90d loan adoption (`k / n`) | 365d any adoption (`k / n`) | Action |
|---|---:|---|---|---|
| `Segment A` (`breadth >= 3`, `credit_months >= 3`) | 651 (15.14%) | 4.92% (32 / 651; 0 cards) | 29.95% (195 / 651) | Primary loan invitation A/B test (card fallback on decline) |
| `Segment E` (mostly `breadth = 2`) | 3,359 (78.13%) | 1.19% (40 / 3,359; 43 any) | 11.85% (398 / 3,359) | Separate `SIPO` bill-autopay timing hypothesis (`d91-120`) |
| `Segment D` (day-90 distress rule) | 2 (0.05%) | 0.00% (0 / 2) | 0.00% (0 / 2) | Credit exclusion (checked continuously at offer time) |

Source: `outputs/04_landmark90_by_segment.csv`, `outputs/p5_ab_sample_size.csv`, `outputs/pbi_fact_landmark90.csv`.

1. Loan-first A/B treatment vs. card fallback trade-off: Within `Segment A`'s `195` adopters over days 91 to 455, `138` take a loan only, `41` take a card only, and `16` take both (`154 / 651 = 23.66%` loans vs `57 / 651 = 8.76%` cards). In the 90-day post-landmark window (`days 91-180`), `Segment A` records `32` loans (`4.92%`) and `0` cards (the earliest card anywhere in Berka is issued on day `203`). Leading the Day-91 A/B test with a loan invitation aligns the treatment with real 90-day demand, while underwriting addresses credit loss (`Segment A` borrowers show `9 / 60 = 15.00%` finished default and `15 / 154 = 9.74%` status `B` or `D`; `outputs/05_segment_loan_outcomes.csv`). Accounts rejected by underwriting or preferring non-credit utility receive a fee-waived payment card fallback without exposing principal.
2. `Segment E` `SIPO` onboarding hypothesis: Berka accounts rarely pay bills by day 90 (`Segment B`, `n = 4`), so `Segment E` (`n = 3,359`, median `60` days to first payment) reflects delayed bill setup rather than absence of bill demand: `2,575 / 3,359` (`76.66%`) of `Segment E` organically start `SIPO` bill payments in days 91 to 365 at median day `151` (`3,297 / 4,500 = 73.27%` overall; `outputs/03_sipo_onboarding_timing.csv`). Pulling that ~day-151 `SIPO` onboarding into days 91 to 120 is a payment-habit hypothesis adapted from digital wallets and carries no claim of causal lift on loans or cards.
3. Offer-time `Segment D` exclusion rule: At day 90, `negative_balance_share > 10%` or `sanction_interest = 1` flags `2 / 4,299` (`0.05%`) accounts, growing to `86` (`2.00%`) by day 365 and `263` (`6.12%`) across full tenure (`outputs/05_exclusion_rule_multi_horizon.csv`). Checked strictly before `loan_date` across all `682` loans, `29` distressed borrowers end unpaid or in debt (`B + D`) at `26 / 29 = 89.66%` (`95% CI 73.61%` to `96.42%`) vs `50 / 653 = 7.66%` without pre-loan distress (`7 / 8 = 87.50%` finished default, `n < 30`; `outputs/05_pre_loan_distress_vs_outcome.csv`), requiring continuous screening at offer time.

Expected descriptive reach (not causal): `651 * 4.92% = 32` `Segment A` loan adopters within 90 days (`154` loans and `195` total adopters over 365 days).

## Prospective A/B test design

- Treatment and primary metric: Day-91 pre-screened loan invitation (eligible after passing offer-time `Segment D` screening and underwriting) vs. control (no proactive offer; organic application open). Primary metric is disbursed loan adoption within 90 days post-offer (`days 91-180`), evaluated strictly by Intent-to-Treat (ITT) across all randomized `Segment A` accounts (`32 / 651 = 4.92%` baseline).
- Randomization, contamination, and peeking: Randomize 1:1 on `account_id` (`user_id` post-KYC in production), stratified by `cohort_month` and `owner_age_band`. Assign any linked accounts sharing a `client_id` or `DISPONENT` household link to the same arm to prevent spillover, and evaluate at a single fixed day-180 horizon without interim peeking.
- Sample-size scenarios (`alpha = 0.05` two-sided, `power = 0.80`, two-proportion z-test): Primary MDE planning targets `+2.0 pp` to `+3.0 pp` (`+40.7%` to `+61.0%` relative lift on `4.92%`), treating `+5.0 pp` (`+101.7%` relative lift) only as an optimistic upper bound.

| Scenario | Window | Baseline (`k / n`) | MDE (rel. lift) | `n` / arm | Total `n` | 10k/mo runtime |
|---|---|---|---:|---:|---:|---:|
| Segment A 90d loan (primary conservative) | 90d | 4.92% (32 / 651) | +2.0 pp (+40.7%) | 2,186 | 4,372 | 5.89 mo (2.89 enroll + 3.0 obs.) |
| Segment A 90d loan (primary moderate) | 90d | 4.92% (32 / 651) | +3.0 pp (+61.0%) | 1,047 | 2,094 | 4.38 mo (1.38 enroll + 3.0 obs.) |
| Segment A 90d loan (upper bound) | 90d | 4.92% (32 / 651) | +5.0 pp (+101.7%) | 430 | 860 | 3.57 mo (0.57 enroll + 3.0 obs.) |
| Segment A card fallback (365d ref.) | 365d | 8.76% (57 / 651) | +3.0 pp (+34.3%) | 1,605 | 3,210 | 14.12 mo (2.12 enroll + 12.0 obs.) |

Source: `outputs/p5_ab_sample_size.csv`.

Berka's 5-year `Segment A` intake (`651`, `10.85/mo`) is underpowered (`193.0` to `398.9` Berka months for `+3.0 pp` to `+2.0 pp`). At `10,000` day-90 accounts per month (`15.14%` `Segment A` share), enrollment takes `1.38` to `2.89` months (`4.38` to `5.89` months total).

- Numeric guardrails and ship criteria: Ship only if ITT 90-day loan adoption beats control (`p < 0.05`, lift `>= +2.0 pp`) AND all four guardrails hold: (1) `0.00%` loans disbursed to accounts failing `Segment D` at offer/disbursement time, (2) 180-day post-offer dormancy increase `<= +0.50 pp` vs control (`0.00%` Segment A baseline), (3) 90-day post-offer distress incidence (`sanction_interest` or `negative_balance_share > 10%`) increase `<= +1.00 pp` vs control (`0.05%` to `0.42%` day-90 to day-180 landmark baseline), and (4) 12-month post-disbursement status `B + D` delinquency among treatment borrowers stays `<= 12.0%` (hard stop above the `9.74%` Segment A benchmark).
