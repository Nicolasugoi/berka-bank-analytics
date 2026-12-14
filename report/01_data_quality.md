# Phase 1 data quality gate report (Berka / PKDD'99)

Real, anonymised Czech retail banking data (`1993-1998`) from the Berka / PKDD'99 Discovery Challenge (`marceloventura/the-berka-dataset`, CC0) in `data/raw/`. Executed in `berka-bank` with Python `3.12.16` (`.venv`), `duckdb==2.0.1`, `pandas==3.1.2`, `matplotlib==3.11.2`, and `scipy==1.18.1`, running `sql/00_staging_duckdb.sql` and `sql/01_data_quality_checks.sql` against a fresh `berka.duckdb`. Core pass/fail checks appear in Section 2, full breakdowns in Appendix A, and the three-account hand trace in Appendix B.

## 1. Methodology guardrails and pre-run SQL fixes

- Real data only: all counts and diagnostics come directly from the 8 CSVs in `data/raw/`, with zero synthetic or substituted data.
- Staging fixes: parsing, date conversion, Czech code translation, `owner_age_band` NULL handling (`'unknown'`), and `is_customer_initiated` tagging live in `sql/00_staging_duckdb.sql`.
- Honest denominators: the grain is `account` (`OWNER` demographics via `stg_disp`), left-truncated accounts (`opened_date <= data_start`) are flagged, `loan_payment` and bank-initiated rows (`interest_credited`, `sanction_interest`, `statement_fee`) are excluded from `counts_toward_breadth`, and `is_customer_initiated` excludes those three bank-initiated groups while keeping customer `loan_payment` for activity and dormancy tracking.
- Sample counts and phrasing: every share carries its sample count (`n`) and exact denominator, with no causal claims or "churn" labels.
- Pre-run audit fixes (`00` to `04`): `sql/00_staging_duckdb.sql` adds `'unknown'` NULL safety on `owner_age_band` and `is_customer_initiated` on `fct_trans`; `sql/01_data_quality_checks.sql` adds pre-opening product event checks and bank-initiated share checks; `sql/02_cohort_retention.sql` and `sql/03_funnel_service_breadth.sql` filter activity metrics on `is_customer_initiated` with sensitivity checks; `sql/04_landmark90_next_best_service.sql` excludes `<= 90` early adopters, applies `is_customer_initiated` conditional aggregation to 90-day flow/activity features (keeping balance and distress metrics over all rows), and adds a 4-row `VALUES` scaffold to Query 6.

## 2. Core data quality pass/fail summary (`01` Queries 1–20)

| Check Category | Observed Result | Expected / Gate Criterion | Status |
|---|---|---|---|
| Raw & staging row counts (`account / client / disp / order / trans / loan / card / district`) | `4,500 / 5,369 / 5,369 / 6,471 / 1,056,320 / 682 / 892 / 77` | Exact PKDD'99 counts | PASS |
| Primary-key uniqueness (6 tables) | `0` duplicate keys across `account`, `client`, `disp`, `trans`, `loan`, `card` | `0` duplicates | PASS |
| Foreign-key integrity (6 FKs) | `0` orphan rows across `trans`, `disp`, `card`, `loan`, `order` | `0` orphans | PASS |
| Date parsing & NULL checks | `dataset_bounds`: `1993-01-01` to `1998-12-31`; `0` NULLs on `opened_date`, `trans_date`, `loan_date`, `issued_date`, `owner_birth_date` (`unknown` age band = `0`) | `0` NULL dates after parsing | PASS |
| Czech code mapping (`fct_trans.service_group`) | `0` `other_unmapped` rows out of `1,056,320` (`0.00%`) | `< ~1%` unmapped | PASS |
| Left truncation (`opened_date <= 1993-01-01`) | `4 / 4,500` accounts (`0.09%`) opened on `1993-01-01`; `4,496` (`99.91%`) non-left-truncated | Quantified & flagged (`is_left_truncated`) | PASS |
| `OWNER` structure (`dim_account` / `stg_disp`) | `4,500 / 4,500` (`100.00%`) accounts have exactly 1 `OWNER`; `0` without owner; `869` `DISPONENT` | 1:1 `OWNER` grain confirmed | PASS |
| Pre-opening events (`trans`, `loan`, `card`) | `0` pre-opening transactions (`days_since_opening < 0`); `0` pre-opening loans (`n=682`); `0` pre-opening cards (`n=892`) | `0` pre-opening events | PASS |
| Bank-initiated transaction share (`is_customer_initiated = FALSE`) | `340,523 / 1,056,320` rows (`32.24%`); `342 / 185,057` account-months (`0.18%`) contain *only* bank postings | Handled via `is_customer_initiated` | INFO / PASS |

*(Full service-group, yearly opening, `order_purpose = NULL`, District 69 `?`, zero-amount, negative-balance, and product-event breakdowns are in Appendix A.)*

## 3. Decisions taken and staging status

1. No post-run staging patches were needed: after applying the pre-run SQL fixes, `00` -> `01` passed every DQ check (`0` PK duplicates, `0` FK orphans, `0` NULL dates, `0` `other_unmapped` codes, `0` pre-opening events), and Phases 0 to 6 ran end to end without further staging edits.
2. Filtering bank-initiated rows (`32.24%` of all rows; `interest_credited` `17.34%`, `statement_fee` `14.75%`, `sanction_interest` `0.15%`; `342 / 185,057` account-months with zero customer activity) prevents passive monthly interest from masking inactivity in `02`, `03`, and `04`, while balance and distress metrics still evaluate all rows.
3. Only `4` accounts (`0.09%`) are left-truncated (`1993-01-01`), `1993` openings spread evenly across months (`75-115/month`), and `0` accounts open in `1998` (`latest_opened = 1997-12-29`). Consequently, all `4,496` non-left-truncated accounts have `>= 367` observable days before `1998-12-31` (`0` right-censored at 365 days in Phase 2), while `197` late-1997 accounts are right-censored for the 455-day landmark window in Phase 3.

## Appendix A: Detailed data quality cuts

### A.1 Full 12 `service_group` and `trans_type` distribution (`01` Queries 8–10, `n = 1,056,320`)

- `other_unmapped` in `stg_trans`: `0` rows (`0.00%`) out of `1,056,320`.
- `trans_type` distribution (`n = 1,056,320`): `debit` = `634,571` (`60.07%`), `credit` = `405,083` (`38.35%`), `cash_withdrawal` (`VYBER` in `type`) = `16,666` (`1.58%`).

| `service_group` | Rows (`n`) | Share (`n / 1,056,320`) | Customer-Initiated | Counts Toward Breadth |
|---|---:|---:|---|---|
| `cash_out` | 274,675 | 0.2600 | Yes | Yes |
| `interest_credited` | 183,114 | 0.1734 | No (bank) | No |
| `cash_in` | 156,743 | 0.1484 | Yes | Yes |
| `statement_fee` | 155,832 | 0.1475 | No (bank) | No |
| `bill_payment` | 118,065 | 0.1118 | Yes | Yes |
| `transfer_out` | 60,972 | 0.0577 | Yes | Yes |
| `transfer_in` | 34,888 | 0.0330 | Yes | Yes |
| `pension_in` | 30,338 | 0.0287 | Yes | Yes |
| `insurance_payment` | 18,500 | 0.0175 | Yes | Yes |
| `loan_payment` | 13,580 | 0.0129 | Yes | No (leakage) |
| `card_withdrawal` | 8,036 | 0.0076 | Yes | Yes |
| `sanction_interest` | 1,577 | 0.0015 | No (bank) | No (risk signal) |

### A.2 Account openings by year (1993–1998) and `owner_age_band` (`01` Queries 4–6, `n = 4,500`)

| Year / Cut | Accounts (`n`) | Share (`n / 4,500`) | Notes |
|---|---:|---:|---|
| Left-truncated (`1993-01-01`) | 4 | 0.0009 | Excluded from headline funnel/cohort/landmark |
| Opened in `1993` | 1,139 | 0.2531 | Monthly range: 75–115/month (96 in Jan 1993; no Jan 1 spike) |
| Opened in `1994` | 439 | 0.0976 | — |
| Opened in `1995` | 661 | 0.1469 | — |
| Opened in `1996` | 1,363 | 0.3029 | Peak opening year |
| Opened in `1997` | 898 | 0.1996 | Latest opening date: `1997-12-29` |
| Opened in `1998` | 0 | 0.0000 | No new accounts opened in 1998 |

`dim_account.owner_age_band` (`n = 4,500`): `under_25` = `983` (`21.84%`), `25_34` = `838` (`18.62%`), `35_49` = `1,219` (`27.09%`), `50_plus` = `1,460` (`32.44%`), `'unknown'` = `0` (`0.00%`). In `stg_client` (`n = 5,369`), female `birth_number` (`MM + 50`) and male `birth_number` parsed with `0` NULLs (`F = 2,645`, `1914-03-01` to `1987-09-27`; `M = 2,724`, `1911-08-20` to `1986-08-13`).

### A.3 Additional staging code cuts (`stg_account`, `stg_order`, `stg_district`)

- `stg_account.statement_frequency` (`n = 4,500`): `monthly` = `4,167` (`92.60%`), `weekly` = `240` (`5.33%`), `after_transaction` = `93` (`2.07%`), `0` unmapped.
- `stg_order.order_purpose` (`n = 6,471`): `bill_payment` = `3,502`, `NULL` (blank `" "` in raw `k_symbol`) = `1,379`, `loan_payment` = `717`, `insurance_payment` = `532`, `leasing` = `341`, `0` unmapped (`order` is banned from landmark features due to missing timestamps and `UVER` leakage).
- `stg_district` (`n = 77`): `1` NULL in `unemployment_1995` and `1` NULL in `crimes_1995` from raw `?` values in District 69 (`Jesenik`).

### A.4 Balance, zero-amount postings, and product event sanity (`01` Queries 13–17)

- Zero-amount postings (`amount <= 0`): `14` rows out of `1,056,320`, all with `amount = 0.0` (`10` `sanction_interest` / `SANKC. UROK` and `4` `interest_credited` / `UROK`); `0` customer-initiated rows have `amount <= 0`. Range: `0.0` to `87,400.0` CZK.
- Negative balances (`balance_after < 0`): `2,999` rows (`0.28%` of `1,056,320`).
- Product events (`product_events`): `loan` (`n = 682`, earliest `1993-07-05`, latest `1998-12-08`, `0` NULL dates, `0` accounts with multiple loans; status `A` finished OK = `203`, `B` finished unpaid = `31`, `C` running OK = `403`, `D` running in debt = `45`), and `card` (`n = 892`, earliest `1993-11-07`, latest `1998-12-29`, `0` NULL dates; `classic` = `659`, `junior` = `145`, `gold` = `88`).

## Appendix B: Phase 3 three-account end-to-end hand trace (`raw -> staging -> landmark90`)

To verify zero data leakage, exact Czech birth-number/gender decoding, `DISPONENT` filtering, `is_customer_initiated` vs. all-transaction risk metrics, and window boundary rules (`0..90` features, `91..455` adoption, `91..365` engagement proxy), three landmark-eligible accounts from distinct segments were traced verbatim from `data/raw/*.csv` through `dim_account`, `fct_trans`, and `product_events` to `landmark90` in `berka.duckdb`.

### Trace 1: `account_id = 8173`, Segment `A_broad_and_regular_inflow` (loan adopter inside window and card after window)
1. **Raw CSVs (`data/raw/`):**
   - `account.csv`: `account_id=8173, district_id=11, frequency='POPLATEK MESICNE', date='930705'`.
   - `district.csv`: `A1=11, A2='Praha - zapad', A3='central Bohemia', A11=9622`.
   - `disp.csv`: 2 rows (`disp_id=9787, client_id=10095, type='OWNER'`; `disp_id=9788, client_id=10096, type='DISPONENT'`).
   - `client.csv`: `client_id=10095, birth_number='765206', district_id=1` (`DISPONENT` `10096` ignored for account grain).
   - `loan.csv`: `loan_id=6678, account_id=8173, date='940520', amount=80340, duration=12, payments=6695.0, status='A'`.
   - `card.csv`: `card_id=1038, disp_id=9787, type='junior', issued='950330 00:00:00'`.
   - `order.csv`: `order_id=41538, account_id=8173, bank_to='MN', account_to=9593391, amount=6695.0, k_symbol='UVER'` (banned from features).
   - `trans.csv`: `423` total rows; `8` rows in days `0..90`:
     - `2477169` (`930705`, day `0`, `PRIJEM`, `VKLAD`, `NaN`, `1100.0`, bal `1100.0`) -> `cash_in`, cust=`True`, breadth=`True`
     - `2477539` (`930804`, day `30`, `PRIJEM`, `VKLAD`, `NaN`, `12900.0`, bal `14000.0`) -> `cash_in`, cust=`True`, breadth=`True`
     - `2477177` (`930805`, day `31`, `PRIJEM`, `PREVOD Z UCTU`, `NaN`, `40840.0`, bal `54840.0`) -> `transfer_in`, cust=`True`, breadth=`True`
     - `3497307` (`930831`, day `57`, `PRIJEM`, `NaN`, `UROK`, `199.0`, bal `55039.0`) -> `interest_credited`, cust=`False`, breadth=`False`
     - `2477540` (`930903`, day `60`, `VYDAJ`, `VYBER`, `NaN`, `17000.0`, bal `38039.0`) -> `cash_out`, cust=`True`, breadth=`True`
     - `2477178` (`930905`, day `62`, `PRIJEM`, `PREVOD Z UCTU`, `NaN`, `40840.0`, bal `78879.0`) -> `transfer_in`, cust=`True`, breadth=`True`
     - `3497308` (`930930`, day `87`, `PRIJEM`, `NaN`, `UROK`, `315.3`, bal `79194.3`) -> `interest_credited`, cust=`False`, breadth=`False`
     - `2477541` (`931003`, day `90`, `VYDAJ`, `VYBER`, `NaN`, `27900.0`, bal `51294.3`) -> `cash_out`, cust=`True`, breadth=`True`
2. **Staging (`dim_account`, `product_events`):**
   - `opened_date=1993-07-05`, `statement_frequency='monthly'`, `is_left_truncated=False`, `owner_client_id=10095`, `n_owners=1`; female `birth_number` `765206` (`52 - 50 = 02`) -> `owner_gender='F'`, `owner_birth_date=1976-02-06`, `owner_age_at_opening=17`, `owner_age_band='under_25'`.
   - `product_events`: `1994-05-20 loan A` (`days_diff = 319`, inside `91..455`) and `1995-03-30 card junior` (`days_diff = 633`, outside `91..455`).
3. **`landmark90` verification (exact match):**
   - `txn_count_90d=6`, `active_days_90d=6`, `breadth_90d=3` (`cash_in`, `transfer_in`, `cash_out`), `has_transfer_in_90d=1`, `credit_months_90d=3` (Jul, Aug, Sep customer credits), `credit_amount_90d=95680.0`, `debit_amount_90d=44900.0`, `avg_balance_90d=46548.20` (over all 8 rows), `min_balance_90d=1100.0`, `negative_balance_share_90d=0.0`, `has_sanction_interest_90d=0`, `priority_score=3` (`+2` breadth>=3 `+1` credit_months>=3), `adopted_loan=1`, `adopted_card=0`, `adopted_any_product=1`, `active_months_4_12_approx=10` (`39` customer txns in days `91..365`).

### Trace 2: `account_id = 5740`, Segment `D_distressed_exclude_from_credit` (sanction interest and negative balance, non-adopter)
1. **Raw CSVs (`data/raw/`):**
   - `account.csv`: `account_id=5740, district_id=43, frequency='POPLATEK MESICNE', date='930416'`.
   - `district.csv`: `A1=43, A2='Hradec Kralove', A3='east Bohemia', A11=9425`.
   - `disp.csv` & `client.csv`: `disp_id=6944, client_id=6944, type='OWNER'`, `birth_number='700313'`.
   - `loan.csv` & `card.csv`: `0` rows. `order.csv`: `order_id=37912, k_symbol='LEASING', amount=2907.0` (excluded).
   - `trans.csv`: `348` total rows; `19` rows in days `0..90`: `14` customer-initiated (`8` `VKLAD`/`cash_in`, `6` `VYBER`/`cash_out`) + `5` bank-initiated (`3452672`, `3452673`, `3452674` `UROK`/`interest_credited`; `1693891` `SLUZBY`/`statement_fee`; and `3452675` on `930630` day `75`, `VYDAJ`, `VYBER`, `k_symbol='SANKC. UROK'`, `amount=2.5` -> `sanction_interest`). Row `1693860` (`930628`, day `73`, `VYDAJ`, `VYBER`, `amount=10500.0`) records `balance=-3724.7`.
2. **Staging (`dim_account`, `product_events`):**
   - `opened_date=1993-04-16`, `owner_gender='M'`, `owner_birth_date=1970-03-13`, `owner_age_at_opening=23`, `owner_age_band='under_25'`, `product_events=0`.
3. **`landmark90` verification (exact match):**
   - `txn_count_90d=14`, `active_days_90d=11`, `breadth_90d=2` (`cash_in`, `cash_out`), `credit_months_90d=4` (Apr–Jul customer credits), `credit_amount_90d=176739.0`, `debit_amount_90d=145400.0`, `avg_balance_90d=39001.326316` (across all `19` rows), `min_balance_90d=-3724.7`, `negative_balance_share_90d=0.052632` (`1 / 19` rows, confirming bank postings remain in the risk denominator), `has_sanction_interest_90d=1`, `priority_score=2` (`+1` breadth=2 `+1` credit_months>=3 `+1` active_days>=10 `-1` sanction_interest), `adopted_loan=0`, `adopted_card=0`, `adopted_any_product=0`, `active_months_4_12_approx=10` (`39` customer txns in days `91..365`).

### Trace 3: `account_id = 105`, Segment `E_other` (mid-breadth `breadth_90d=2`, card adopter inside window and loan after window)
1. **Raw CSVs (`data/raw/`):**
   - `account.csv`: `account_id=105, district_id=21, frequency='POPLATEK MESICNE', date='970710'` (`539` days before `1998-12-31`; `455d` window ends `1998-10-08`).
   - `district.csv`: `A1=21, A2='Tabor', A3='south Bohemia', A11=9104`.
   - `disp.csv` & `client.csv`: `disp_id=127, client_id=127, type='OWNER'`, `birth_number='506227'`.
   - `card.csv`: `card_id=17, disp_id=127, type='classic', issued='980607 00:00:00'`.
   - `loan.csv`: `loan_id=4989, account_id=105, date='981205', amount=352704, duration=48, payments=7348.0, status='C'`.
   - `order.csv`: `order_id=29578, account_id=105, bank_to='UV', account_to=58251345, amount=7348.0, k_symbol='UVER'` (demonstrating why `order.csv` is banned: it reflects the day-513 loan).
   - `trans.csv`: `59` total rows; `6` rows in days `0..90`: `5` customer-initiated (`32642` `970710` `800.0`, `32723` `970809` `15100.0`, `32724` `970908` `3400.0`, `32645` `970920` `5577.0` `VKLAD`/`cash_in`; `32725` `971008` day `90` `VYBER`/`cash_out` `3200.0`) + `1` bank-initiated (`3534001` `970930` day `82` `UROK`/`interest_credited` `38.0`).
2. **Staging (`dim_account`, `product_events`):**
   - `opened_date=1997-07-10`, female `birth_number` `506227` (`62 - 50 = 12`) -> `owner_gender='F'`, `owner_birth_date=1950-12-27`, `owner_age_at_opening=46`, `owner_age_band='35_49'`.
   - `product_events`: `1998-06-07 card classic` (`days_diff = 332`, inside `91..455`) and `1998-12-05 loan C` (`days_diff = 513`, outside `91..455`).
3. **`landmark90` verification (exact match):**
   - `txn_count_90d=5`, `active_days_90d=5`, `breadth_90d=2` (`cash_in`, `cash_out`), `credit_months_90d=3` (Jul, Aug, Sep), `credit_amount_90d=24877.0`, `debit_amount_90d=3200.0`, `avg_balance_90d=17917.833333` (across all 6 rows), `min_balance_90d=800.0`, `negative_balance_share_90d=0.0`, `has_sanction_interest_90d=0`, `priority_score=2` (`+1` breadth=2 `+1` credit_months>=3), `adopted_loan=0`, `adopted_card=1`, `adopted_any_product=1`, `active_months_4_12_approx=10` (`17` customer txns in days `91..365`).
