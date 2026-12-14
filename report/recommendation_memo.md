# Cross-sell targeting and A/B test memo (Berka / PKDD'99)

To: Product and Growth Lead | From: Data Analytics | Date: 2026-12-14  
Subject: Next-best-service offer targeting, risk guardrails, and A/B test proposal (Berka 1993 to 1998, digital-wallet analogue)

## Decision summary

Target `Segment A` (`breadth_90d >= 3` and `credit_months_90d >= 3` without day-90 distress; `n = 651`, `15.14%` of `4,299` landmark accounts) on day 91 with a payment card as the default low-risk offer, or a pre-screened loan gated by underwriting. Nudge `Segment E` (`n = 3,359`) toward bill autopay (`SIPO`), exclude `Segment D` (`negative_balance_share > 10%` or `sanction_interest = 1`) at offer time, and validate incremental lift via a 1:1 A/B test on digital-wallet cohort volume.

## Target segment, first offer, and exclusion rule

`Segment A` averages `9.27` active months (days 91 to 365) with `0.00%` 180-day dormancy (`breadth 3+`), and `195 / 651 = 29.95%` adopt a second product within 365 days (95% CI `26.56%` to `33.58%`), a `2.09x` descriptive lift over the `617 / 4,299 = 14.35%` base rate (`outputs/04_landmark90_by_segment.csv`, `outputs/02_dormancy_by_breadth.csv`).

| Segment | Accounts (`n`) | 90d adoption (`k / n`) | 365d adoption (`k / n`) | Action |
|---|---:|---|---|---|
| `Segment A` (`breadth >= 3`, `credit_months >= 3`) | 651 (15.14%) | 4.92% (32 / 651) | 29.95% (195 / 651) | Primary cross-sell test (card or gated loan) |
| `Segment E` (mostly `breadth = 2`) | 3,359 (78.13%) | 1.28% (43 / 3,359) | 11.85% (398 / 3,359) | Bill autopay (`SIPO`) activation nudge |
| `Segment D` (day-90 distress rule) | 2 (0.05%) | 0.00% (0 / 2) | 0.00% (0 / 2) | Credit exclusion (checked at offer time) |

Source: `outputs/04_landmark90_by_segment.csv`, `outputs/p5_ab_sample_size.csv`, `outputs/pbi_fact_landmark90.csv`.

Demand favors loans (`Segment A`: `154 / 651 = 23.66%` loans vs `57 / 651 = 8.76%` cards; `breadth 3+`: `155 / 655 = 23.66%` vs `57 / 655 = 8.70%`; `outputs/04_landmark90_by_breadth.csv`), but finished loans default at `31 / 234 = 13.25%` (`19 / 121 = 15.70%` at `91-365d`; `27 / 164 = 16.46%` without day-90 distress; `outputs/05_finished_loan_bad_rate.csv`, `report/charts/06_risk_guardrails.png`). Launching with a payment card avoids principal default risk, whereas loans require credit underwriting. `Segment E` lags on outgoing payments (median `60` days; `1 / 4,495 = 0.02%` first transitions to `bill_payment`; `outputs/03_time_to_first_event.csv`, `outputs/03_service_transition_matrix.csv`), which fits a low-risk `SIPO` bill-autopay nudge.

The `Segment D` rule excludes `2 / 4,299 = 0.05%` at day 90 (`outputs/05_exclusion_rule_sizing.csv`), expanding to `86` (`2.00%`) by day 365 and `263` (`6.12%`) across full tenure (`outputs/05_exclusion_rule_multi_horizon.csv`). Before disbursement across all `682` loans, `29` distressed borrowers show `7 / 8 = 87.50%` finished default (`26 / 29 = 89.66%` status `B` or `D`) vs `24 / 226 = 10.62%` without pre-loan distress (`outputs/05_pre_loan_distress_vs_outcome.csv`), so the distress check must run at offer time.

Expected descriptive reach (not causal): `651 * 29.95% = 195` adopters over 365 days (`31.60%` of `617` landmark adopters), or `32` (`4.92%`) within 90 days.

## Prospective A/B test design

- Hypothesis: A targeted day-91 offer to `Segment A` increases 90-day second-product adoption vs. control (no offer).
- Design: `account_id` (`user_id` post-KYC in production) randomized 1:1 stratified by `cohort_month` and `owner_age_band`; primary metric is adoption within 90 days post-offer (days 91 to 180).
- Guardrails: 90d/180d dormancy, `negative_balance_share`, `sanction_interest`, and 12-month status `B` or `D` delinquency (`report/charts/06_risk_guardrails.png`).

| Scenario (`alpha = 0.05` two-sided, `power = 0.80`) | Window | Baseline (`k / n`) | MDE | `n` / arm | Total `n` | 10k/mo runtime |
|---|---|---|---:|---:|---:|---:|
| Segment A primary 90d test (recommended) | 90d | 4.92% (32 / 651) | +5.0 pp | 430 | 860 | 3.57 mo (0.57 enroll + 3.0 obs.) |
| Segment A stricter 90d MDE | 90d | 4.92% (32 / 651) | +3.0 pp | 1,047 | 2,094 | 4.38 mo (1.38 enroll + 3.0 obs.) |
| Segment A 365d reference benchmark | 365d | 29.95% (195 / 651) | +5.0 pp | 1,376 | 2,752 | 13.82 mo (1.82 enroll + 12.0 obs.) |
| Non-distressed pool (`A+B+C+E`) 90d | 90d | 1.84% (79 / 4,297) | +2.0 pp | 1,082 | 2,164 | 3.22 mo (0.22 enroll + 3.0 obs.) |

Source: `outputs/p5_ab_sample_size.csv`.

Berka's 5-year `Segment A` intake (`651`, `10.85/mo`) is underpowered (`79.3` Berka months for `860` accounts). At `10,000` day-90 accounts per month (`15.14%` `Segment A` share), enrollment takes `0.57` months (under 3 weeks) before the 90-day outcome window (`3.57` months total) and a 12-month risk check. Ship only if 90-day adoption exceeds control (`p < 0.05`, `>= MDE`) with zero guardrail degradation.
