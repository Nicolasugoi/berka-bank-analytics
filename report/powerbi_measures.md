# Power BI star schema and DAX measure definitions

The Phase 6 Power BI export (`python/analyze_and_plot.py`) writes 6 normalized star-schema CSVs under `outputs/pbi_*.csv`, all reconciled against `outputs/02_*` through `outputs/05_*`. The completed 3-page workbook lives in `power bi/berka-bank.pbix` with a static visual export in `power bi/berka-bank.pdf`.

## Data model and relationships

| Table | Grain (`PK`) | Rows | Purpose |
|---|---|---:|---|
| `pbi_dim_account` | `account_id` | 4,500 | Account attributes, OWNER demographics, funnel/dormancy flags, waterfall stage |
| `pbi_fact_landmark90` | `account_id` | 4,299 | Landmark 90 features (days 0 to 90), segments, priority score, adoption (91 to 455d), exclusion flags |
| `pbi_fact_loans` | `loan_id` (`account_id` FK) | 682 | Loan status (`A/B/C/D`), timing buckets, day-90 and pre-loan distress flags |
| `pbi_fact_cohort_monthly` | `cohort_month` + `month_index` | 779 | Censoring-safe monthly active rate (`M0` to `M12`) across 60 opening cohorts |
| `pbi_fact_calendar_monthly` | `calendar_month` | 72 | Monthly account openings, active accounts, customer txns, sanction/neg-balance counts (1993 to 1998) |
| `pbi_fact_service_transitions` | `first_group` + `second_group` | 4 | First-to-second customer breadth group transitions within 365 days (`n = 4,495`) |

Source: `outputs/pbi_dim_account.csv`, `outputs/pbi_fact_landmark90.csv`, `outputs/pbi_fact_loans.csv`, `outputs/pbi_fact_cohort_monthly.csv`, `outputs/pbi_fact_calendar_monthly.csv`, `outputs/pbi_fact_service_transitions.csv`.

Model relationships:
1. `pbi_dim_account[account_id]` (1) to (1) `pbi_fact_landmark90[account_id]`, cross-filter direction `Single` from `pbi_dim_account` to `pbi_fact_landmark90` (Page 1 slicers bind to `pbi_dim_account[owner_age_band]` and `pbi_dim_account[statement_frequency]`; Page 3 visuals use `pbi_fact_landmark90[segment]` and `pbi_fact_landmark90[priority_score]` directly).
2. `pbi_dim_account[account_id]` (1) to (`*`) `pbi_fact_loans[account_id]`, cross-filter direction `Single`.
3. `pbi_fact_cohort_monthly`, `pbi_fact_calendar_monthly`, and `pbi_fact_service_transitions` remain standalone summary tables so `opened_date`, `cohort_month`, and `loan_date` do not introduce ambiguous active date relationships. Page 2 cohort visuals pull both `cohort_year` and `month_index` directly from `pbi_fact_cohort_monthly` rather than unlinked `pbi_dim_account`.

Calculated column on `pbi_fact_loans` (for categorical X-axis display on Page 3, sorted by `has_pre_loan_distress` descending):

```dax
Pre-loan distress label =
IF(
    'pbi_fact_loans'[has_pre_loan_distress] = 1,
    "Pre-loan distress",
    "No pre-loan distress"
)
```

## Page 1: KPI and activation funnel

Visuals: `owner_age_band` and `statement_frequency` slicers (`pbi_dim_account`), dynamic `Key Takeaway` summary box, 6 KPI cards with sparklines and reference callouts (`Total Accounts`, `Funnel Eligible Accounts`, `First Payment 30d Rate`, `Second Product 365d Rate`, `Bad Loan Rate (Finished)`, `Adopted Any Rate`), horizontal bar milestone chart (`First Credit 30d Rate` -> `First Payment 30d Rate` -> `Breadth 2+ 90d Rate` -> `Breadth 3+ 90d Rate` -> `Second Product 365d Rate`), clustered bar chart comparing `Breadth 2+ 90d Rate` and `First Payment 30d Rate` by `owner_age_band`, and dual-line monthly `customer_transactions` and `customer_active_accounts` trend (`pbi_fact_calendar_monthly`).

```dax
Total Accounts = COUNTROWS('pbi_dim_account')

Left Truncated Accounts =
CALCULATE(
    COUNTROWS('pbi_dim_account'),
    'pbi_dim_account'[is_left_truncated] = TRUE()
)

Funnel Eligible Accounts =
CALCULATE(
    COUNTROWS('pbi_dim_account'),
    'pbi_dim_account'[is_funnel_eligible_365d] = TRUE()
)

First Credit 30d Count =
CALCULATE(
    COUNTROWS('pbi_dim_account'),
    'pbi_dim_account'[is_funnel_eligible_365d] = TRUE(),
    'pbi_dim_account'[first_credit_30d] = 1
)

First Credit 30d Rate =
DIVIDE([First Credit 30d Count], [Funnel Eligible Accounts])

First Payment 30d Rate =
DIVIDE(
    CALCULATE(
        COUNTROWS('pbi_dim_account'),
        'pbi_dim_account'[is_funnel_eligible_365d] = TRUE(),
        'pbi_dim_account'[first_payment_30d] = 1
    ),
    [Funnel Eligible Accounts]
)

Breadth 2+ 90d Rate =
DIVIDE(
    CALCULATE(
        COUNTROWS('pbi_dim_account'),
        'pbi_dim_account'[is_funnel_eligible_365d] = TRUE(),
        'pbi_dim_account'[breadth_90d] >= 2
    ),
    [Funnel Eligible Accounts]
)

Breadth 3+ 90d Rate =
DIVIDE(
    CALCULATE(
        COUNTROWS('pbi_dim_account'),
        'pbi_dim_account'[is_funnel_eligible_365d] = TRUE(),
        'pbi_dim_account'[breadth_90d] >= 3
    ),
    [Funnel Eligible Accounts]
)

Second Product 365d Rate =
DIVIDE(
    CALCULATE(
        COUNTROWS('pbi_dim_account'),
        'pbi_dim_account'[is_funnel_eligible_365d] = TRUE(),
        'pbi_dim_account'[second_product_365d] = 1
    ),
    [Funnel Eligible Accounts]
)

Median Days to First Payment =
CALCULATE(
    MEDIAN('pbi_dim_account'[days_to_first_payment]),
    'pbi_dim_account'[is_funnel_eligible_365d] = TRUE()
)
```

## Page 2: Cohort retention and service breadth

Visuals: pooled M0 to M12 monthly active-rate line chart (`pbi_fact_cohort_monthly[month_index]`), `month_index x cohort_year` (`1993` to `1997`) active-rate heatmap matrix (both `month_index` and `cohort_year` from `pbi_fact_cohort_monthly`), 180-day dormancy rate and mean active months 4 to 12 combo chart by `pbi_dim_account[breadth_90d_bucket]`, account distribution bar chart by `pbi_dim_account[breadth_90d_bucket]` (`Funnel Eligible Accounts`: `295`, `3,515`, `686`), 365-day product adoption rate bar chart by `pbi_dim_account[breadth_90d_bucket]` (`Second Product 365d Rate`: `5.08%`, `8.25%`, `23.18%`), and first-to-second customer service group bar chart (`pbi_fact_service_transitions`).

```dax
Cohort Eligible Accounts =
SUM('pbi_fact_cohort_monthly'[eligible_accounts])

Cohort Active Accounts =
SUM('pbi_fact_cohort_monthly'[active_accounts])

Cohort Active Rate =
DIVIDE([Cohort Active Accounts], [Cohort Eligible Accounts])

Dormancy Eligible Accounts =
CALCULATE(
    COUNTROWS('pbi_dim_account'),
    'pbi_dim_account'[is_dormancy_eligible_270d] = TRUE()
)

Dormant 180d Accounts =
CALCULATE(
    COUNTROWS('pbi_dim_account'),
    'pbi_dim_account'[is_dormancy_eligible_270d] = TRUE(),
    'pbi_dim_account'[is_dormant_180d] = 1
)

Dormancy 180d Rate =
DIVIDE([Dormant 180d Accounts], [Dormancy Eligible Accounts])

Avg Active Months 4-12 =
CALCULATE(
    AVERAGE('pbi_dim_account'[active_months_4_12_approx]),
    'pbi_dim_account'[is_funnel_eligible_365d] = TRUE()
)

Transition Share =
DIVIDE(
    SUM('pbi_fact_service_transitions'[accounts]),
    CALCULATE(
        SUM('pbi_fact_service_transitions'[accounts]),
        ALLEXCEPT('pbi_fact_service_transitions', 'pbi_fact_service_transitions'[first_group])
    )
)
```

## Page 3: Landmark 90, segments, and risk guardrails

Visuals: 4,500-account waterfall table (`pbi_dim_account[landmark_waterfall_stage]`, noting `3_early_adopter_le_90d = 0`), `Recommendation & A/B test sizing` summary text box (`Segment A` card-first or underwritten loan targeting, `Segment E` `SIPO` bill-autopay nudge, offer-time `Segment D` exclusion, and 1:1 A/B sizing at `430` per arm / `860` total for `+5.0 pp` MDE over 90 days), segment adoption rate bar chart with dynamic Wilson 95% error bars and small-cell flag (`pbi_fact_landmark90[segment]`), loan vs. card adoption rate clustered bar chart by segment (`Adopted Loan Rate`, `Adopted Card Rate`), priority-score (`0` to `5`) calibration column chart (`pbi_fact_landmark90[priority_score]`), separate finished-loan bad rate column charts by `time_to_loan_bucket` and by `Pre-loan distress label` (`pbi_fact_loans`), loan status distribution donut chart (`A / B / C / D`, `n = 682`), and yearly sanction-interest postings line chart (`pbi_fact_calendar_monthly`).

```dax
Landmark Accounts = COUNTROWS('pbi_fact_landmark90')

Adopted Any Count = SUM('pbi_fact_landmark90'[adopted_any_product])

Adopted Any Rate =
DIVIDE([Adopted Any Count], [Landmark Accounts])

Adopted 90d Post Rate =
DIVIDE(SUM('pbi_fact_landmark90'[adopted_any_90d_post]), [Landmark Accounts])

Adopted Loan Rate =
DIVIDE(SUM('pbi_fact_landmark90'[adopted_loan]), [Landmark Accounts])

Adopted Card Rate =
DIVIDE(SUM('pbi_fact_landmark90'[adopted_card]), [Landmark Accounts])

Base Adoption Rate =
CALCULATE([Adopted Any Rate], ALL('pbi_fact_landmark90'))

Lift vs Base =
DIVIDE([Adopted Any Rate], [Base Adoption Rate])

Small Cell Flag =
IF([Landmark Accounts] < 30, "Small cell (n < 30)", "OK")

Adoption CI95 Low =
VAR n = [Landmark Accounts]
VAR p = [Adopted Any Rate]
VAR z = 1.959964
VAR z2 = z * z
RETURN
    IF(
        n > 0,
        (p + z2 / (2 * n) - z * SQRT(p * (1 - p) / n + z2 / (4 * n * n))) / (1 + z2 / n),
        BLANK()
    )

Adoption CI95 High =
VAR n = [Landmark Accounts]
VAR p = [Adopted Any Rate]
VAR z = 1.959964
VAR z2 = z * z
RETURN
    IF(
        n > 0,
        (p + z2 / (2 * n) + z * SQRT(p * (1 - p) / n + z2 / (4 * n * n))) / (1 + z2 / n),
        BLANK()
    )

Total Loans = COUNTROWS('pbi_fact_loans')

Finished Loans =
CALCULATE(
    COUNTROWS('pbi_fact_loans'),
    'pbi_fact_loans'[is_finished_loan] = 1
)

Finished Unpaid Loans =
CALCULATE(
    COUNTROWS('pbi_fact_loans'),
    'pbi_fact_loans'[is_bad_loan] = 1
)

Bad Loan Rate (Finished) =
DIVIDE([Finished Unpaid Loans], [Finished Loans])

Trouble Loan Share (B+D) =
DIVIDE(
    CALCULATE(
        COUNTROWS('pbi_fact_loans'),
        'pbi_fact_loans'[is_trouble_bd_loan] = 1
    ),
    [Total Loans]
)

Excluded Credit Accounts (90d) =
CALCULATE(
    COUNTROWS('pbi_fact_landmark90'),
    'pbi_fact_landmark90'[is_excluded_credit] = 1
)

Excluded Credit Share (90d) =
DIVIDE([Excluded Credit Accounts (90d)], [Landmark Accounts])

Excluded Credit Accounts (Full Window) =
CALCULATE(
    COUNTROWS('pbi_fact_landmark90'),
    'pbi_fact_landmark90'[is_excluded_credit_full] = 1
)
```
