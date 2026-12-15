# Next-best-service targeting and risk guardrails in retail banking (Berka / PKDD'99)

This analysis examines how early account behavior in days 0 to 90 after opening relates to adopting a second product (loan or payment card) in days 91 to 455 and staying active over the following 12 months. Using real, anonymised Czech retail banking data from 1993 to 1998 (`4,500` accounts, `1,056,320` transactions), the study targets next-best-service offers and sizes a prospective A/B experiment as an operational analogue for a digital wallet.

1. Monthly activity sits at a `99%+` ceiling across primary checking accounts, so payment activation and third-service breadth drive account separation. All `4,496 / 4,496` (`100.00%`) eligible accounts receive a customer-initiated credit on day 0 (`<= 30` days), whereas `947 / 4,496` (`21.06%`) make a customer payment within 30 days (median `60` days), and `3,515 / 4,496` (`78.18%`) stop at 2 services (`cash_in -> cash_out`). Pooled monthly active rates hold between `99.11%` (`4,456 / 4,496` at M1) and `100.00%` (`4,496 / 4,496` at M0), while 180-day dormancy (`16 / 4,496 = 0.36%`) concentrates in single-service accounts (`13 / 295 = 4.41%`).
2. Early breadth of 3 or more service groups co-occurs with twice the base adoption rate, outperforming the additive priority score. Among `4,299` landmark-eligible accounts, `breadth_90d >= 3` (`n = 655`) adopts a loan or card at `196 / 655 = 29.92%` (`95% CI 26.54%` to `33.54%`), a `2.08x` lift over the `617 / 4,299 = 14.35%` base rate (`95% CI 13.34%` to `15.43%`). Its pre-specified operational rule, `Segment A` (`breadth >= 3`, `credit_months >= 3`, no day-90 distress; `n = 651`, `15.14%` of landmark), adopts at `195 / 651 = 29.95%` (`95% CI 26.56%` to `33.58%`, `2.09x` lift). Because the heuristic `priority_score` inverts at `score = 2` (`10.62%` below `13.73%` at `score = 1`), targeting uses `Segment A` directly.
3. Day-90 financial distress flags `2 / 4,299` (`0.05%`) accounts, whereas pre-loan distress identifies severe credit risk across `682` loans. Finished loans default at `31 / 234 = 13.25%` (`95% CI 9.49%` to `18.19%`), and `Segment A` loans default at `9 / 60 = 15.00%` finished (`15 / 154 = 9.74%` status `B` or `D`). Expanding the `Segment D` rule to all pre-loan history (`trans_date < loan_date`) flags `29 / 682` borrowers, where `26 / 29 = 89.66%` (`95% CI 73.61%` to `96.42%`) end unpaid or running in debt (`B + D`, vs `50 / 653 = 7.66%` without pre-loan distress; `7 / 8 = 87.50%` finished, `n < 30`). Credit offers therefore require continuous distress screening at offer time plus underwriting.

## Dataset provenance and analytical design

The dataset comes from the CC0 Kaggle mirror `marceloventura/the-berka-dataset` (PKDD'99 Discovery Challenge by Petr Berka and Marta Sochorova), covering `1993-01-01` to `1998-12-31`. Every raw table is parsed in `sql/00_staging_duckdb.sql` and checked in `sql/01_data_quality_checks.sql` before analysis.

| Check category | Observed result | Expected criterion | Status |
|---|---|---|---|
| Staging row counts (`account / client / disp / order / trans / loan / card / district`) | `4,500 / 5,369 / 5,369 / 6,471 / 1,056,320 / 682 / 892 / 77` | Exact PKDD'99 counts | PASS |
| Primary-key duplicates and foreign-key orphans | `0` duplicate PKs (6 tables); `0` orphan FKs (6 FKs) | `0` errors | PASS |
| Date parsing and Czech code mapping | `0` NULL dates; `0` `other_unmapped` rows in `1,056,320` txns | `< 1%` unmapped, `0` NULLs | PASS |
| Left-truncated accounts (`opened_date <= 1993-01-01`) | `4 / 4,500` (`0.09%`); `4,496 / 4,500` (`99.91%`) observable from opening | Flagged in `dim_account` | PASS |
| `OWNER` disposition grain (`dim_account`) | `4,500 / 4,500` (`100.00%`) have 1 `OWNER`; `869` `DISPONENT` ignored | 1:1 `OWNER` per account | PASS |
| Pre-opening events (`trans`, `loan`, `card`) | `0 / 0 / 0` events with `event_date < opened_date` | `0` pre-opening events | PASS |
| Bank-initiated transactions (`is_customer_initiated = FALSE`) | `340,523 / 1,056,320` rows (`32.24%`); `342 / 185,057` account-months (`0.18%`) bank-only | Excluded from activity/breadth | PASS |

Source: `report/01_data_quality.md` (Section 2, derived from `sql/01_data_quality_checks.sql`).

Four guardrails prevent leakage and denominator distortion across the SQL pipeline:

1. Customer-initiated filtering (`is_customer_initiated`): `interest_credited` (`183,114` rows), `statement_fee` (`155,832`), and `sanction_interest` (`1,577`) are posted by the bank. Excluding them from monthly active rate, dormancy, and 90-day activity features prevents passive monthly interest from masking inactivity, while keeping all `1,056,320` rows when computing account balances and risk signals.
2. Service breadth scope (`counts_toward_breadth`): Breadth counts distinct customer service groups excluding `loan_payment` (`UVER`, `13,580` rows), because repaying a loan implies a loan already exists. Note that `VYBER KARTOU` (`card_withdrawal`) represents ATM cash withdrawals by card, not merchant card purchases.
3. Permanent `order` table ban: `stg_order` (`6,471` rows) lacks a creation date and contains `717` `loan_payment` (`UVER`) instructions that exist because a loan was issued. It is excluded from all landmark features. A raw-to-staging-to-landmark hand trace of three accounts (`account_id = 8173`, `5740`, `105`) in `report/01_data_quality.md` Appendix B confirms zero leakage across boundaries.
4. Censoring and inactivity definitions: No account-closure timestamp exists in Berka. Monthly active rate measures `>= 1` customer-initiated transaction per fully observed month, and 180-day dormancy measures `>= 180` silent days before `1998-12-31` among accounts open at least 270 days. Neither metric is account closure.

## Finding 1: Monthly activity hits a ceiling, while payment activation and breadth separate accounts

Every account that enters the 365-day funnel is reconciled explicitly before measuring milestones. Because the latest account opening date in the dataset is `1997-12-29` (`367` days before `1998-12-31`), zero accounts are right-censored at 365 days.

| Reconciliation stage | Accounts (`n`) | Share of total (`n / 4,500`) |
|---|---:|---:|
| `1_left_truncated` (`opened_date <= 1993-01-01`) | 4 | 0.09% |
| `2_right_censored_365d` (`opened_date + 365d > 1998-12-31`) | 0 | 0.00% |
| `3_funnel_eligible` | 4,496 | 99.91% |
| Total accounts | 4,500 | 100.00% |

Source: `outputs/03_funnel_denominator_reconciliation.csv`.

Within the `4,496` eligible accounts, initial funding happens on opening day, whereas outgoing payments lag by two months. Every account opens with a `cash_in` deposit (`VKLAD`), and `4,495 / 4,496` (`99.98%`) add a second distinct service group within 365 days (median `30.0` days), most often `cash_out` (`2,896 / 4,495 = 64.43%`), `transfer_in` (`859 / 4,495 = 19.11%`), or `pension_in` (`739 / 4,495 = 16.44%`), while `bill_payment` accounts for `1 / 4,495` (`0.02%`) of first transitions.

| Milestone (non-nested, denominator `n = 4,496`) | Accounts (`k`) | Rate (`k / 4,496`) | Timing note (`p25 / median / p75`) |
|---|---:|---:|---|
| First customer credit `<= 30` days | 4,496 | 100.00% | `0 / 0 / 0` days (`0` never credited) |
| First customer payment `<= 30` days | 947 | 21.06% | `60 / 60 / 120` days (`4,496` ever paid) |
| Service breadth `>= 2` groups (days 0 to 90) | 4,201 | 93.44% | `cash_in` + `cash_out` most common |
| Service breadth `>= 3` groups (days 0 to 90) | 686 | 15.26% | Minority reaching a third group early |
| Second product (`loan` or `card`, days 0 to 365) | 464 | 10.32% | `0` adopted in days 0 to 90 |

Source: `outputs/03_activation_funnel.csv`, `outputs/03_time_to_first_event.csv`.

![Activation and early service breadth milestones](charts/01_activation_funnel.png)

Source: `outputs/03_activation_funnel.csv`, `outputs/03_funnel_denominator_reconciliation.csv`.

Across the 60 monthly opening cohorts (`1993-01` to `1997-12`), pooled customer-initiated monthly active rates hold above `99%` from `M0` (`4,496 / 4,496 = 100.00%`) through `M12` (`4,414 / 4,432 = 99.59%`, with `64` December 1997 accounts right-censored at `M12`). The lowest pooled month is `M1` (`4,456 / 4,496 = 99.11%`), the lowest single monthly cohort cell is `1996-01` at `M1` (`93 / 106 = 87.74%`), and the lowest aggregated cohort-year cell is `1997` at `M12` (`823 / 834 = 98.68%`). Sensitivity checks including bank postings or the `4` left-truncated accounts change `M1` from `99.11%` to `99.40%` (Appendix A). Because primary checking accounts receive regular inflows, monthly active rate does not discriminate between accounts; `78.18%` (`3,515 / 4,496`) sit at `breadth = 2` (`cash_in` + `cash_out`) as their default state.

![Cohort monthly active rate M0 to M12](charts/02_cohort_active_rate.png)

Source: `outputs/02_pooled_active_rate.csv`, `outputs/02_cohort_active_rate_matrix.csv`, `outputs/02_sensitivity_pooled_active_rate.csv`.

End-of-window 180-day dormancy is `16 / 4,496 = 0.36%` (`14 / 4,496 = 0.31%` when bank-initiated rows are counted). Even though active calendar months in days 91 to 365 vary narrowly between `8.96` and `9.27` across early breadth groups (`n = 4,496`), `180`-day dormancy concentrates in single-service accounts (`13 / 295 = 4.41%` at breadth `1`, `3 / 3,515 = 0.09%` at breadth `2`, and `0 / 686 = 0.00%` at breadth `3+`), while days 91 to 365 product adoption rises `4.56x` from `15 / 295 = 5.08%` (`breadth = 1`) through `290 / 3,515 = 8.25%` (`breadth = 2`) to `159 / 686 = 23.18%` (`breadth = 3+`).

![Early service breadth versus engagement, adoption, and dormancy](charts/03_breadth_vs_engagement.png)

Source: `outputs/03_breadth_vs_engagement.csv`, `outputs/02_dormancy_by_breadth.csv`.

Bill payment (`SIPO`) rarely appears inside days 0 to 90 (`108 / 4,496 = 2.40%`), yet `3,297 / 4,500` (`73.27%`) accounts eventually execute `SIPO` transactions (median first payment on day `150`, IQR `137` to `163`), and `3,365 / 4,500` (`74.78%`) hold cross-sectional `SIPO` orders in `stg_order` (`outputs/03_sipo_onboarding_timing.csv`). Within `Segment E` (`n = 3,359`), `2,575 / 3,359` (`76.66%`) organically start `SIPO` between days `91` and `365` (median day `151`).

## Finding 2: Early breadth of 3+ groups adopts at twice the base rate and avoids the priority-score inversion

To separate baseline observation from outcome measurement cleanly, the Landmark 90 cohort uses features in days 0 to 90 and measures loan or card adoption in days 91 to 455. Across all `4,500` accounts, the earliest observed loan appears on day `102` and the earliest card on day `203`, so zero accounts are excluded as early adopters (`<= 90` days).

| Waterfall stage (mutually exclusive order) | Accounts (`n`) | Share of total (`n / 4,500`) |
|---|---:|---:|
| `1_left_truncated` (`opened_date <= 1993-01-01`) | 4 | 0.09% |
| `2_right_censored_455d` (`opened_date > 1997-10-02`) | 197 | 4.38% |
| `3_early_adopter_le_90d` (loan or card `<= 90` days) | 0 | 0.00% |
| `4_landmark_eligible` | 4,299 | 95.53% |
| Total accounts | 4,500 | 100.00% |

Source: `outputs/04_landmark90_waterfall.csv`, `outputs/04_early_adopters_summary.csv`.

Among the `4,299` landmark-eligible accounts, `617` (`14.35%`, `95% CI 13.34%` to `15.43%`) adopt a second product in days 91 to 455: `408` take a loan (`9.49%`, `95% CI 8.65%` to `10.40%`), `242` take a card (`5.63%`, `95% CI 4.98%` to `6.36%`), and `33` take both. Adoption rises sharply once an account uses 3 or more customer service groups in days 0 to 90.

| Breadth (days 0 to 90) | Accounts (`n`) | Adopted any (`k`) | Any rate (95% CI) | Loan rate (`k / n`) | Card rate (`k / n`) | Active months 4 to 12 |
|---|---:|---:|---|---|---|---|
| `1` group | 283 | 23 | 8.13% (5.48% to 11.90%) | 5.30% (15 / 283) | 2.83% (8 / 283) | 8.96 |
| `2` groups | 3,361 | 398 | 11.84% (10.79% to 12.98%) | 7.08% (238 / 3,361) | 5.27% (177 / 3,361) | 9.20 |
| `3_plus` groups | 655 | 196 | 29.92% (26.54% to 33.54%) | 23.66% (155 / 655) | 8.70% (57 / 655) | 9.27 |
| Landmark total | 4,299 | 617 | 14.35% (13.34% to 15.43%) | 9.49% (408 / 4,299) | 5.63% (242 / 4,299) | 9.20 |

Source: `outputs/04_landmark90_by_breadth.csv`, `outputs/04_landmark90_base_rates.csv`.

The pre-specified mutually exclusive rule segments (`D -> A -> B -> C -> E` in `sql/04_landmark90_next_best_service.sql`) operationalize `breadth_90d >= 3` as `Segment A` by adding regular monthly inflows (`credit_months >= 3`) and removing day-90 distressed accounts. Because `4,161 / 4,299` (`96.79%`) landmark accounts have `>= 3` credit months in days 0 to 90, `Segment A` (`n = 651`) differs from `breadth >= 3` (`n = 655`) by only `4` accounts (`credit_months_90d = 2`: `account_id = 8073, 263, 1948, 2537`), adopting at `195 / 651 = 29.95%` (`138` loan-only, `41` card-only, `16` both = `195`; `0 / 651` 180-day dormant). Within days 91 to 180, all `32` `Segment A` adoptions are loans (`0` cards). Two segments have fewer than 30 accounts (`Segment B` `n = 4` and `Segment D` `n = 2`), so their point rates carry wide confidence intervals and are flagged as small cells.

| Rule segment (first match wins) | Accounts (`n`) | Share (`n / 4,299`) | Adopted any (`k`) | Rate (95% CI) | Descriptive lift | Active months 4 to 12 | Small cell |
|---|---:|---:|---:|---|---:|---:|---|
| `A_broad_and_regular_inflow` | 651 | 15.14% | 195 | 29.95% (26.56% to 33.58%) | 2.09x | 9.27 | No |
| `B_recurring_bill_payer` | 4 | 0.09% | 1 | 25.00% (4.56% to 69.94%) | 1.74x | 9.75 | Yes (`n < 30`) |
| `C_single_service` | 283 | 6.58% | 23 | 8.13% (5.48% to 11.90%) | 0.57x | 8.96 | No |
| `D_distressed_exclude_from_credit` | 2 | 0.05% | 0 | 0.00% (0.00% to 65.76%) | 0.00x | 10.00 | Yes (`n < 30`) |
| `E_other` (mostly breadth `= 2`) | 3,359 | 78.13% | 398 | 11.85% (10.80% to 12.99%) | 0.83x | 9.20 | No |

Source: `outputs/04_landmark90_by_segment.csv`.

![Landmark 90 rule segments versus second-product adoption](charts/04_segment_adoption_ci.png)

Source: `outputs/04_landmark90_by_segment.csv`, `outputs/04_landmark90_base_rates.csv`.

The heuristic `priority_score` (ranging from `0` to `5`) fails to rank adoption monotonically across all `4,299` accounts (`score = 0`: `1 / 6 = 16.67%`, small cell `n < 30`; `score = 1`: `53 / 386 = 13.73%`; `score = 2`: `331 / 3,117 = 10.62%`; `score = 3`: `200 / 684 = 29.24%`; `score = 4`: `2 / 10 = 20.00%`, small cell `n < 30`; `score = 5`: `30 / 96 = 31.25%`). Querying `landmark90` shows why `score = 2` underperforms `score = 1`: `1,111 / 3,117` (`35.64%`) of `score = 2` accounts are `50_plus` accounts with `breadth = 2` and `credit_months >= 3`, which adopt loans or cards at `65 / 1,111 = 5.85%` (`650` `cash_in + pension_in` accounts at `0 / 650`, `408` `cash_in + cash_out` at `65 / 408 = 15.93%`, and `53` `cash_in + transfer_in` at `0 / 53`; `1` additional `50_plus` `breadth = 2` account, `account_id = 3790`, scores `2` via `active_days >= 10` with `0` adoptions). By contrast, `score = 1` includes `123` `breadth = 2` accounts without 3 credit months that adopt at `32 / 123 = 26.02%`. Rather than retuning heuristic weights after seeing outcomes, targeting relies on the pre-specified `Segment A` rule (`breadth >= 3` and `credit_months >= 3`, `n = 651`, `29.95%`), isolating the `breadth >= 3` signal without an inversion.

![Priority score calibration versus second-product adoption](charts/05_priority_score_calibration.png)

Source: `outputs/04_landmark90_by_priority_score.csv`, `outputs/04_landmark90_base_rates.csv`.

Stratified and window-sensitivity checks confirm that the `breadth >= 3` ordering holds across demographics, time, and landmark cutoffs (full tables in Appendix C):

- Age-band stratification (`outputs/04_stratified_breadth_age_band.csv`): Within all four owner age bands, `3_plus` ranks first (`under_25`: `42 / 123 = 34.15%`, `25_34`: `39 / 151 = 25.83%`, `35_49`: `65 / 199 = 32.66%`, `50_plus`: `50 / 182 = 27.47%`). Within `50_plus`, `breadth = 1` (`8 / 46 = 17.39%`) exceeds `breadth = 2` (`79 / 1,151 = 6.86%`), where `650` `cash_in + pension_in` accounts recorded zero adoptions.
- Cohort-year stratification (`outputs/04_stratified_breadth_cohort_year.csv`): Overall adoption rises from `1993` (`110 / 1,135 = 9.69%`) to `1997` (`165 / 701 = 23.54%`), and `3_plus` outranks both `1` and `2` in every single year (`23.21%` in 1993 to `38.58%` in 1997).
- Landmark 30/60/90-day sensitivity (`outputs/04_landmark_sensitivity_30_60_90.csv`): `breadth = 3_plus` stays rank #1 at `L = 30`, `60`, and `90` in both fixed-455d (`38.31%`, `39.00%`, `29.92%`) and rolling-365d (`35.45%`, `35.78%`, `29.92%`) windows. By design, `Segment A` has structurally `n = 0` at `L = 30` because days 0 to 30 span at most 2 calendar months (`credit_months >= 3` is impossible); at `L = 60`, `Segment A` ranks #2 (`120 / 314 = 38.22%` fixed) behind small-cell `Segment B` (`6 / 14 = 42.86%`, `95% CI 21.38%` to `67.41%`).

## Finding 3: Day-90 distress is rare, yet pre-loan distress identifies 89.66% (B+D) credit trouble

Across the entire dataset, `682` loans exist (`1:1` with accounts, `0` left-truncated): `203` finished OK (`A`, `29.77%`), `31` finished unpaid (`B`, `4.55%`), `403` running OK (`C`, `59.09%`), and `45` running in debt (`D`, `6.60%`). For the overall portfolio, bad-loan rate uses matured finished loans only (`B / (A + B) = 31 / 234 = 13.25%`, `95% CI 9.49%` to `18.19%`) so `403` unmatured running `C` loans do not understate credit loss. Within the `29` pre-loan-distress borrowers, however, `21` hold longer-duration running loans (`avg 42.3` to `54.0` months vs `24.0` months for `8` finished loans), leaving only `n = 8` finished loans (`7 / 8 = 87.50%`, `95% CI 52.91%` to `97.76%`). Because status `D` (`19` loans) is observed delinquency, `(B + D) / total_loans = 26 / 29 = 89.66%` (`95% CI 73.61%` to `96.42%`) vs `50 / 653 = 7.66%` without pre-loan distress (`11.7x` relative trouble share) provides the firmer exclusion-rule denominator (`outputs/05_pre_loan_distress_vs_outcome.csv`). Across landmark segments, `Segment A`'s `154` loans default at `9 / 60 = 15.00%` finished (`15 / 154 = 9.74%` status `B + D`, vs `15 / 98 = 15.31%` finished and `33 / 238 = 13.87%` `B + D` in `Segment E`; `outputs/05_segment_loan_outcomes.csv`).

| Cohort / cut | Total loans (`n`) | Status `A / B / C / D` | Finished (`A + B`) | Finished bad rate `B / (A + B)` (95% CI) | Trouble `(B + D) / n` (95% CI) |
|---|---:|---|---:|---|---|
| Overall (`stg_loan`) | 682 | `203 / 31 / 403 / 45` | 234 | 13.25% (`31 / 234`, 9.49% to 18.19%) | 11.14% (`76 / 682`, 9.00% to 13.73%) |
| `0_90d` to loan | 0 | `0 / 0 / 0 / 0` | 0 | No loans issued `<= 90d` | No loans issued `<= 90d` |
| `91_365d` to loan (`102-365d`) | 300 | `102 / 19 / 163 / 16` | 121 | 15.70% (`19 / 121`, 10.29% to 23.23%) | 11.67% (`35 / 300`, 8.51% to 15.79%) |
| `1_2y` to loan (`366-697d`) | 382 | `101 / 12 / 240 / 29` | 113 | 10.62% (`12 / 113`, 6.18% to 17.65%) | 10.73% (`41 / 382`, 8.01% to 14.24%) |
| `over_2y` to loan | 0 | `0 / 0 / 0 / 0` | 0 | No loans issued `> 730d` | No loans issued `> 730d` |
| Pre-loan distress (`trans_date < loan_date`)* | 29 | `1 / 7 / 2 / 19` | 8 | 87.50% (`7 / 8`, 52.91% to 97.76%) | 89.66% (`26 / 29`, 73.61% to 96.42%) |
| No pre-loan distress (`trans_date < loan_date`) | 653 | `202 / 24 / 401 / 26` | 226 | 10.62% (`24 / 226`, 7.24% to 15.31%) | 7.66% (`50 / 653`, 5.86% to 9.95%) |

*Small cell (`finished_loans = 8 < 30`). Source: `outputs/05_loan_status_distribution.csv`, `outputs/05_finished_loan_bad_rate.csv`, `outputs/05_bad_rate_by_time_to_loan.csv`, `outputs/05_pre_loan_distress_vs_outcome.csv`.

Loans granted earlier (`91_365d`) show a higher point finished bad rate (`15.70%`) than `1_2y` loans (`10.62%`), but their 95% confidence intervals overlap (`10.29%-23.23%` vs `6.18%-17.65%`) and `1_2y` loans are less mature (`29.58%` finished vs `40.33%`), with nearly identical `(B + D) / n` shares (`11.67%` vs `10.73%`).

Day-90 distress alone misses most pre-loan risk:

- Day-90 landmark window (`outputs/05_early_distress_vs_loan_outcome.csv`, `outputs/05_exclusion_rule_sizing.csv`): Exactly `2 / 4,299` (`0.05%`, `95% CI 0.01%` to `0.17%`) landmark accounts satisfy the distress rule in days 0 to 90 (`1` with `negative_balance_share_90d > 10%` and `2` with `sanction_interest`), matching `Segment D` (`n = 2`: accounts `5740` and `8957`). Neither took a loan, leaving `0` rows in `distress_signal_90d` and `408` loans in `no_distress_signal_90d` (`27 / 164 = 16.46%` finished unpaid, `25` running in debt).
- Multi-horizon expansion (`outputs/05_exclusion_rule_multi_horizon.csv`): Within `landmark90` (`n = 4,299`), accounts meeting the distress rule grow from `2` (`0.05%`) at day 90 to `18` (`0.42%`) by day 180, `86` (`2.00%`) by day 365, and `263` (`6.12%`, `95% CI 5.44%` to `6.87%`) across the full observed window.
- Pre-loan and post-loan timing (`outputs/05_pre_loan_distress_vs_outcome.csv`, `outputs/05_post_loan_distress_timing.csv`): Evaluating the identical distress rule strictly before `loan_date` across all `682` loans flags `29` distressed borrowers (`1 A, 7 B, 2 C, 19 D`), where `26 / 29 = 89.66%` end unpaid or in debt (`B + D`, vs `50 / 653 = 7.66%` without pre-loan distress) and `7 / 8 = 87.50%` of finished loans fail (`n < 30`, vs `24 / 226 = 10.62%`). Most remaining defaults incur sanction interest and negative balances after disbursement (`29 / 31` status-B and `43 / 45` status-D accounts ever receive `sanction_interest`).

![Credit risk guardrails: finished-loan bad rate and multi-horizon exclusion sizing](charts/06_risk_guardrails.png)

Source: `outputs/05_finished_loan_bad_rate.csv`, `outputs/05_bad_rate_by_time_to_loan.csv`, `outputs/05_pre_loan_distress_vs_outcome.csv`, `outputs/05_exclusion_rule_multi_horizon.csv`, `outputs/05_portfolio_distress_by_year.csv`.

## Recommendation and experiment summary

Decision details and sample-size calculations appear in `report/recommendation_memo.md` and `outputs/p5_ab_sample_size.csv`:

1. Prioritize `Segment A` (`n = 651`, `15.14%` of landmark, `29.95%` 365-day adoption, `4.92%` 90-day loan baseline with `0` cards in days `91-180`) for a single-treatment Day-91 A/B test of a pre-screened loan invitation (subject to offer-time `Segment D` screening and underwriting), routing credit declines or non-credit preferences to a fee-waived payment card fallback. Separately, test a `SIPO` bill-autopay prompt on `Segment E` (`n = 3,359`) to pull organic day-151 `SIPO` onboarding forward into days `91-120`.
2. Apply `Segment D` (`negative_balance_share > 10%` or `sanction_interest = 1`) continuously at offer time rather than once at day 90 (`2` excluded at day 90; `263` across full tenure; `26 / 29 = 89.66%` status `B + D` when present pre-loan).
3. Size the randomized 1:1 ITT A/B test on `Segment A`'s `32 / 651 = 4.92%` 90-day loan baseline (`alpha = 0.05`, `power = 0.80`): detecting a realistic `+2.0 pp` to `+3.0 pp` MDE (`+40.7%` to `+61.0%` relative lift) requires `2,186` to `1,047` accounts per arm (`4,372` to `2,094` total), with `+5.0 pp` (`430` per arm) as an upper bound. Both exceed Berka's 5-year Segment A intake (`651` accounts) and require digital-wallet cohort volume.

## Limitations

- Historical domain and cash mix: Berka records Czech retail banking in 1993 to 1998, where `64.43%` (`2,896 / 4,495`) of first transitions move from `cash_in` to `cash_out`, and `VYBER KARTOU` measures card cash withdrawals rather than merchant point-of-sale purchases.
- Account grain vs. user grain: `dim_account` uses `OWNER` demographics (`4,500` accounts), ignoring `869` `DISPONENT` secondary users who may transact on the same account.
- Missing marketing and closure logs: The dataset records no campaign impressions, eligibility rules, fee waivers, or account closure timestamps.
- Observational inference only: Self-selection into `3+` services reflects unobserved intent, income, or borrowing plans. Per the Gate 2 decision, the optional logistic regression check (`adoption ~ breadth + age_band + cohort_year`) was deferred for future follow-up; this report relies on direct age-band and cohort-year stratification, and causal lift requires the proposed A/B test.

## Appendix

### Appendix A: Phase 2 sensitivity tables

Comparing customer-initiated activity on non-left-truncated accounts (`n = 4,496`) against all transactions (including bank interest/fees) and including the `4` left-truncated accounts (`n = 4,500` M0 to M11, `n = 4,436` M12) leaves M0 to M12 monthly active rates within `0.40` percentage points (`M3`: `0.9947` vs `0.9987`; `M1`: `0.9911` vs `0.9940`; `M12`: `0.9959` vs `0.9977`).

| Month index | `n` (non-trunc.) | Headline (cust., non-trunc.) | All txns (non-trunc.) | `n` (incl. trunc.) | Cust. (incl. trunc.) | All txns (incl. trunc.) |
|---:|---:|---:|---:|---:|---:|---:|
| 0 | 4,496 | 1.0000 | 1.0000 | 4,500 | 1.0000 | 1.0000 |
| 1 | 4,496 | 0.9911 | 0.9940 | 4,500 | 0.9911 | 0.9940 |
| 2 | 4,496 | 0.9933 | 0.9962 | 4,500 | 0.9933 | 0.9962 |
| 3 | 4,496 | 0.9947 | 0.9987 | 4,500 | 0.9947 | 0.9987 |
| 6 | 4,496 | 0.9993 | 0.9993 | 4,500 | 0.9993 | 0.9993 |
| 9 | 4,496 | 0.9980 | 0.9991 | 4,500 | 0.9980 | 0.9991 |
| 12 | 4,432 | 0.9959 | 0.9977 | 4,436 | 0.9959 | 0.9977 |

Source: `outputs/02_sensitivity_pooled_active_rate.csv` (13 rows total, M0 to M12).

| Dormancy definition (`>= 180` days silent before `1998-12-31`) | Eligible accounts (`n`) | Dormant accounts (`k`) | Dormant rate (`k / n`) |
|---|---:|---:|---:|
| `1_headline_cust_non_trunc` | 4,496 | 16 | 0.0036 |
| `2_sens_all_txns_non_trunc` | 4,496 | 14 | 0.0031 |
| `3_sens_cust_incl_trunc` | 4,500 | 16 | 0.0036 |
| `4_sens_all_txns_incl_trunc` | 4,500 | 14 | 0.0031 |

Source: `outputs/02_sensitivity_dormancy_180d.csv`.

### Appendix B: Secondary Phase 2 cuts and cohort matrix summary

| Cut type / value | Accounts (`n`) | First credit `<= 30d` | Breadth `>= 2` (90d) | Avg active months (4 to 12) |
|---|---:|---:|---:|---:|
| Age band: `under_25` | 982 | 1.0000 | 0.8595 | 9.22 |
| Age band: `25_34` | 838 | 1.0000 | 0.9463 | 9.21 |
| Age band: `35_49` | 1,218 | 1.0000 | 0.9475 | 9.20 |
| Age band: `50_plus` | 1,458 | 1.0000 | 0.9671 | 9.18 |
| Statement: `monthly` | 4,163 | 1.0000 | 0.9373 | 9.19 |
| Statement: `weekly` | 240 | 1.0000 | 0.8958 | 9.27 |
| Statement: `after_transaction` | 93 | 1.0000 | 0.9032 | 9.31 |

Source: `outputs/03_funnel_by_age_band.csv`, `outputs/03_funnel_by_statement_frequency.csv`.

All `4,496` eligible accounts start with `cash_in` (`outputs/03_first_service_summary.csv`), and `4,495` (`0.9998`) add a second distinct group within 365 days (median `30.0` days). Across the full `60 x 13` cohort-month matrix (`779` rows in `outputs/02_cohort_active_rate_matrix.csv`), `770 / 779` cells exceed `95.0%`; the minimum cell is `1996-01` at `M1` (`93 / 106 = 0.8774`).

| First group | Second group | Accounts (`k`) | Share within first group (`k / 4,495`) |
|---|---|---:|---:|
| `cash_in` | `cash_out` | 2,896 | 0.6443 |
| `cash_in` | `transfer_in` | 859 | 0.1911 |
| `cash_in` | `pension_in` | 739 | 0.1644 |
| `cash_in` | `bill_payment` | 1 | 0.0002 |

Source: `outputs/03_service_transition_matrix.csv`, `outputs/03_first_service_summary.csv`.

### Appendix C: Phase 3 cohort-year, stratified, and 30/60/90 sensitivity tables

Note: Per the Gate 2 decision, the optional logistic regression check (`adoption ~ breadth + age_band + cohort_year`) is deferred for future work; this section presents the direct stratified tables.

| Cohort year | Accounts (`n`) | Adopted any (`k`) | Adoption rate (95% CI) | Breadth `3+` share | Avg active months 4 to 12 |
|---:|---:|---:|---|---:|---:|
| 1993 | 1,135 | 110 | 0.0969 (0.0810 to 0.1155) | 0.1480 | 9.20 |
| 1994 | 439 | 46 | 0.1048 (0.0795 to 0.1369) | 0.1253 | 9.19 |
| 1995 | 661 | 84 | 0.1271 (0.1038 to 0.1546) | 0.1331 | 9.21 |
| 1996 | 1,363 | 212 | 0.1555 (0.1373 to 0.1757) | 0.1592 | 9.19 |
| 1997 | 701 | 165 | 0.2354 (0.2055 to 0.2682) | 0.1812 | 9.20 |

Source: `outputs/04_landmark90_by_cohort_year.csv`.

| Age band | Breadth 90d | Accounts (`n`) | Adopted any (`k`) | Any rate (95% CI) | Loan rate (`k / n`) | Card rate (`k / n`) |
|---|---|---:|---:|---|---|---|
| `under_25` | `1` | 133 | 11 | 0.0827 (0.0468 to 0.1420) | 0.0451 (6 / 133) | 0.0376 (5 / 133) |
| `under_25` | `2` | 695 | 88 | 0.1266 (0.1039 to 0.1534) | 0.0590 (41 / 695) | 0.0748 (52 / 695) |
| `under_25` | `3_plus` | 123 | 42 | 0.3415 (0.2636 to 0.4289) | 0.2114 (26 / 123) | 0.1545 (19 / 123) |
| `25_34` | `1` | 42 | 0 | 0.0000 (0.0000 to 0.0838) | 0.0000 (0 / 42) | 0.0000 (0 / 42) |
| `25_34` | `2` | 600 | 107 | 0.1783 (0.1498 to 0.2110) | 0.1183 (71 / 600) | 0.0683 (41 / 600) |
| `25_34` | `3_plus` | 151 | 39 | 0.2583 (0.1951 to 0.3335) | 0.2119 (32 / 151) | 0.0662 (10 / 151) |
| `35_49` | `1` | 62 | 4 | 0.0645 (0.0254 to 0.1545) | 0.0323 (2 / 62) | 0.0323 (2 / 62) |
| `35_49` | `2` | 915 | 124 | 0.1355 (0.1149 to 0.1592) | 0.0929 (85 / 915) | 0.0470 (43 / 915) |
| `35_49` | `3_plus` | 199 | 65 | 0.3266 (0.2653 to 0.3945) | 0.2814 (56 / 199) | 0.0653 (13 / 199) |
| `50_plus` | `1` | 46 | 8 | 0.1739 (0.0909 to 0.3072) | 0.1522 (7 / 46) | 0.0217 (1 / 46) |
| `50_plus` | `2` | 1,151 | 79 | 0.0686 (0.0554 to 0.0847) | 0.0356 (41 / 1,151) | 0.0356 (41 / 1,151) |
| `50_plus` | `3_plus` | 182 | 50 | 0.2747 (0.2150 to 0.3437) | 0.2253 (41 / 182) | 0.0824 (15 / 182) |

Source: `outputs/04_stratified_breadth_age_band.csv`.

| Cohort year | Breadth 90d | Accounts (`n`) | Adopted any (`k`) | Any rate (95% CI) | Small cell |
|---:|---|---:|---:|---|---|
| 1993 | `1` | 67 | 3 | 0.0448 (0.0153 to 0.1236) | No |
| 1993 | `2` | 900 | 68 | 0.0756 (0.0600 to 0.0947) | No |
| 1993 | `3_plus` | 168 | 39 | 0.2321 (0.1747 to 0.3015) | No |
| 1994 | `1` | 28 | 1 | 0.0357 (0.0063 to 0.1771) | Yes (`n < 30`) |
| 1994 | `2` | 356 | 31 | 0.0871 (0.0620 to 0.1210) | No |
| 1994 | `3_plus` | 55 | 14 | 0.2545 (0.1581 to 0.3830) | No |
| 1995 | `1` | 48 | 2 | 0.0417 (0.0115 to 0.1398) | No |
| 1995 | `2` | 525 | 57 | 0.1086 (0.0847 to 0.1381) | No |
| 1995 | `3_plus` | 88 | 25 | 0.2841 (0.2004 to 0.3858) | No |
| 1996 | `1` | 92 | 8 | 0.0870 (0.0447 to 0.1623) | No |
| 1996 | `2` | 1,054 | 135 | 0.1281 (0.1093 to 0.1496) | No |
| 1996 | `3_plus` | 217 | 69 | 0.3180 (0.2596 to 0.3826) | No |
| 1997 | `1` | 48 | 9 | 0.1875 (0.1019 to 0.3194) | No |
| 1997 | `2` | 526 | 107 | 0.2034 (0.1712 to 0.2399) | No |
| 1997 | `3_plus` | 127 | 49 | 0.3858 (0.3057 to 0.4727) | No |

Source: `outputs/04_stratified_breadth_cohort_year.csv`.

| Horizon mode | Landmark (`L`) | Outcome window | Group | Accounts (`n`) | Adopted (`k`) | Rate (95% CI) | Rank | Note |
|---|---:|---|---|---:|---:|---|---:|---|
| `fixed_455d` | 30 | `days_31_455` | `breadth = 3_plus` | 261 | 100 | 0.3831 (0.3263 to 0.4434) | 1 | Top breadth bucket |
| `fixed_455d` | 30 | `days_31_455` | `Segment A` | 0 | 0 | 0.0000 (NA) | NA | Structural `n = 0` (`<= 2` cal. months) |
| `fixed_455d` | 30 | `days_31_455` | `Segment E` | 2,160 | 331 | 0.1532 (0.1387 to 0.1690) | 2 | Behind small-cell B (`n = 2`) |
| `fixed_455d` | 60 | `days_61_455` | `breadth = 3_plus` | 459 | 179 | 0.3900 (0.3464 to 0.4353) | 1 | Top breadth bucket |
| `fixed_455d` | 60 | `days_61_455` | `Segment A` | 314 | 120 | 0.3822 (0.3302 to 0.4370) | 2 | Behind small-cell B (`6 / 14`) |
| `fixed_455d` | 90 | `days_91_455` | `breadth = 3_plus` | 655 | 196 | 0.2992 (0.2654 to 0.3354) | 1 | Top breadth bucket |
| `fixed_455d` | 90 | `days_91_455` | `Segment A` | 651 | 195 | 0.2995 (0.2656 to 0.3358) | 1 | Top segment |
| `rolling_365d` | 30 | `days_31_395` | `breadth = 3_plus` | 268 | 95 | 0.3545 (0.2996 to 0.4134) | 1 | Top breadth bucket |
| `rolling_365d` | 30 | `days_31_395` | `Segment A` | 0 | 0 | 0.0000 (NA) | NA | Structural `n = 0` (`<= 2` cal. months) |
| `rolling_365d` | 60 | `days_61_425` | `breadth = 3_plus` | 464 | 166 | 0.3578 (0.3155 to 0.4024) | 1 | Top breadth bucket |
| `rolling_365d` | 60 | `days_61_425` | `Segment A` | 318 | 109 | 0.3428 (0.2928 to 0.3965) | 2 | Behind small-cell B (`5 / 14`) |
| `rolling_365d` | 90 | `days_91_455` | `breadth = 3_plus` | 655 | 196 | 0.2992 (0.2654 to 0.3354) | 1 | Top breadth bucket |
| `rolling_365d` | 90 | `days_91_455` | `Segment A` | 651 | 195 | 0.2995 (0.2656 to 0.3358) | 1 | Top segment |

Source: `outputs/04_landmark_sensitivity_30_60_90.csv` (summary of 13 representative rows across all 48 exported rows).

### Appendix D: Phase 4 yearly portfolio distress, post-loan timing, and DQ audit links

| Calendar year | Transactions (`n`) | Sanction rows | Accounts hit (sanction) | Accounts with neg. balance | Negative-balance txn share |
|---:|---:|---:|---:|---:|---:|
| 1993 | 28,205 | 9 | 5 | 6 | 0.0005 |
| 1994 | 91,628 | 118 | 42 | 46 | 0.0019 |
| 1995 | 133,022 | 130 | 50 | 54 | 0.0016 |
| 1996 | 196,779 | 188 | 67 | 66 | 0.0015 |
| 1997 | 284,409 | 407 | 107 | 99 | 0.0027 |
| 1998 | 322,277 | 725 | 141 | 162 | 0.0048 |

Source: `outputs/05_portfolio_distress_by_year.csv`.

| Loan status | Loans (`n`) | Distress in days 0 to 90 | Pre-loan distress (`trans_date < loan_date`) | Ever sanction interest | Ever negative balance |
|---|---:|---:|---:|---:|---:|
| `A` (finished OK) | 203 | 0 | 1 | 5 | 0 |
| `B` (finished unpaid) | 31 | 0 | 7 | 29 | 31 |
| `C` (running OK) | 403 | 0 | 2 | 3 | 0 |
| `D` (running in debt) | 45 | 0 | 19 | 43 | 45 |

Source: `outputs/05_post_loan_distress_timing.csv`.

Full data-quality details (all 12 `service_group` mappings, 1993 to 1997 account openings, `1,379` `order_purpose = NULL` rows, District 69 `Jesenik` `?` values, `14` zero-amount bank postings) and the verbatim three-account hand trace (`account_id = 8173`, `5740`, `105`) are documented in `report/01_data_quality.md` Appendix A and Appendix B.
