# Interview Q&A and 2-minute project story

## Two-minute project story

I built this project to study a common fintech activation problem: new users open an account, complete a first deposit, and stall before adopting a second product. Because real e-wallet data is proprietary, I used the Berka PKDD'99 Czech retail banking dataset (`4,500` accounts, `1.056M` transactions, `682` loans, and `892` payment cards from 1993 to 1998) in DuckDB, Python, and Power BI to size target segments, set credit risk guardrails, and design an A/B test.

I started with a data quality gate and fixed two traps before analyzing any rates. First, `32.24%` (`340,523 / 1,056,320`) of transaction rows are bank-initiated interest, statement fees, and sanction interest, so I added an `is_customer_initiated` flag in SQL staging (`sql/00_staging_duckdb.sql`). Second, to prevent leakage and denominator drift, I banned the timestamp-less `order` table, excluded `loan_payment` from service breadth, and built a mutually exclusive `4,500`-account waterfall leaving `4,299` landmark-eligible accounts where features come strictly from days 0 to 90 and product adoption is measured in days 91 to 455.

Three findings stand out. On engagement, `100.00%` (`4,496 / 4,496`) of eligible accounts receive a credit on day 0, whereas `21.06%` (`947 / 4,496`) make a payment within 30 days (median `60` days), and `180`-day dormancy sits mostly in single-service accounts (`4.41%` vs `0.00%` at breadth `3+`). On cross-sell, `Segment A` (breadth `>= 3` and regular inflows in days 0 to 90, `n = 651`) adopts a second product at `29.95%` (`195 / 651`, 95% CI `26.56%` to `33.58%`), double the `14.35%` base rate (`617 / 4,299`), and avoids an inversion in the additive priority score caused by `50+` pension accounts at score `2`. On credit risk, finished loans default at `13.25%` (`31 / 234`), and among the `29` loans with pre-loan distress (`trans_date < loan_date`), `7` of `8` finished loans (`87.50%`) defaulted. Putting those together, I recommend targeting `Segment A` with a card-first offer or underwritten loan, running `Segment D` distress exclusions continuously at offer time, and testing incremental lift in a 1:1 A/B test sized to `430` accounts per arm at `+5.0 pp` MDE over a 90-day outcome window.

## Seven technical questions and answers

### 1. Why exclude the 4 left-truncated accounts from the 4,500-account denominator?

Accounts opened on `1993-01-01` (`4 / 4,500 = 0.09%`) opened on the first day of observed transactions, so their true opening date and first-90-day behavior may predate the log. Keeping them would corrupt day-0 time-to-event medians and `M0` cohort rates. I flagged them in `dim_account.is_left_truncated`, excluded them from headline funnel and landmark denominators, and verified via sensitivity checks (`outputs/02_sensitivity_pooled_active_rate.csv`, `outputs/02_sensitivity_dormancy_180d.csv`) that including them leaves `M1` (`99.11%`) and 180-day dormancy (`0.36%`) unchanged to four decimals.

### 2. Why ban the `order` table as a landmark feature?

`stg_order` (`6,471` rows) stores active permanent payment orders with no creation timestamp, and `717` rows carry `k_symbol = 'UVER'` (`loan_payment`), which exist only after a loan is issued. For example, in our hand trace (`report/01_data_quality.md` Appendix B), `account_id = 105` has `order_id = 29578` (`UVER`, `7,348` CZK) that pays the monthly installment on a loan issued on day `513`. Including `order` in days 0 to 90 features would leak future loan outcomes back into baseline targeting.

### 3. Why separate `is_customer_initiated` from balance and distress metrics?

Bank postings (`interest_credited` `183,114`, `statement_fee` `155,832`, and `sanction_interest` `1,577`) represent `32.24%` of all rows, and `342 / 185,057` (`0.18%`) account-months contain zero customer transactions. Excluding them from monthly active rate, dormancy, and `credit_months_90d` stops passive monthly interest from inflating retention and breadth. At the same time, keeping all rows for `avg_balance_90d`, `negative_balance_share_90d`, and `has_sanction_interest_90d` catches any bank fee or overdraft posting that pushes an account negative (`outputs/05_portfolio_distress_by_year.csv`).

### 4. How is the adoption denominator reconciled?

Every one of the `4,500` accounts is placed in one mutually exclusive stage in `outputs/04_landmark90_waterfall.csv`: `4` left-truncated (`0.09%`), minus `197` right-censored accounts opened after `1997-10-02` with fewer than `455` observable days (`4.38%`), minus `0` early adopters with a loan or card in days 0 to 90 (`0.00%`; earliest observed loan is day `102`, earliest card is day `203`), leaving `4,299` landmark-eligible accounts (`95.53%`).

### 5. Why did `priority_score` fail to rank adoption monotonically, and how did you handle it?

In `outputs/04_landmark90_by_priority_score.csv`, adoption drops from `13.73%` (`53 / 386`) at `score = 1` to `10.62%` (`331 / 3,117`) at `score = 2`, and dips again at small-cell `score = 4` (`2 / 10 = 20.00%`). Querying `landmark90` shows that `1,111 / 3,117` (`35.64%`) of `score = 2` accounts are `50_plus` accounts with `breadth = 2` and `credit_months >= 3`, which adopt loans or cards at `65 / 1,111 = 5.85%` (`650` `cash_in + pension_in` accounts at `0 / 650`, `408` `cash_in + cash_out` at `65 / 408 = 15.93%`, and `53` `cash_in + transfer_in` at `0 / 53`; `1` additional `50_plus` `breadth = 2` account, `account_id = 3790`, scores `2` via `active_days >= 10` with `0` adoptions). I kept the score audit visible and recommended `Segment A` (`breadth >= 3` and `credit_months >= 3`, `n = 651`, `29.95%`) directly, which removes the inversion without post-hoc weight tuning.

### 6. Why does early breadth of 3+ groups not prove causal lift?

Accounts choosing 3 or more services within 90 days self-select based on unobserved income, financial activity, or upcoming credit demand. Even after stratifying within `owner_age_band` (`25.83%` to `34.15%` for `3+`) and `cohort_year` (`23.21%` to `38.58%` for `3+`), unmeasured intent remains (`outputs/04_stratified_breadth_age_band.csv`, `outputs/04_stratified_breadth_cohort_year.csv`). Measuring incremental lift requires the randomized 1:1 A/B experiment in `report/recommendation_memo.md`.

### 7. What would change with real MoMo e-wallet data?

Berka lacks four elements needed in production at MoMo: (1) pre-activation signup and KYC drop-off logs (every Berka account opens with a day-0 cash deposit), (2) campaign impression and promo-exposure logs to separate organic adoption from offer lift, (3) merchant QR/card purchase events (`VYBER KARTOU` in Berka is ATM cash withdrawal) and account-closure timestamps (Berka only measures 180-day dormancy), and (4) unit economics such as promo cost per retained user, net take-rate, and credit loss provisions to size offer ROI.
