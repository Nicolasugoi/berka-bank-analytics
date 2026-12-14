-- ============================================================================
-- 00_staging_duckdb.sql
-- Berka / PKDD'99 Czech Bank -> typed staging + analysis tables (DuckDB)
--
-- Input : data/raw/{account,client,disp,order,trans,loan,card,district}.csv
--         Kaggle mirror: marceloventura/the-berka-dataset (CC0)
-- Notes : original files use ';' delimiter, YYMMDD dates, '?' for missing and
--         Czech category codes. read_csv auto-detects the delimiter; every raw
--         column is loaded as VARCHAR first so no value is silently coerced.
-- Run   : duckdb berka.duckdb < sql/00_staging_duckdb.sql   (from repo root)
-- ============================================================================

-- ---------- helpers ---------------------------------------------------------
-- Strip quotes/spaces, map '?' and '' to NULL.
CREATE OR REPLACE MACRO clean_text(s) AS
    NULLIF(NULLIF(REPLACE(TRIM(CAST(s AS VARCHAR)), '"', ''), '?'), '');

-- Parse a YYMMDD value (e.g. '930115' or 930115) into a DATE in the 1900s.
CREATE OR REPLACE MACRO parse_yymmdd(s) AS
    CASE
        WHEN clean_text(s) IS NULL THEN NULL
        ELSE make_date(
            1900 + CAST(SUBSTR(LPAD(clean_text(s), 6, '0'), 1, 2) AS INTEGER),
            CAST(SUBSTR(LPAD(clean_text(s), 6, '0'), 3, 2) AS INTEGER),
            CAST(SUBSTR(LPAD(clean_text(s), 6, '0'), 5, 2) AS INTEGER)
        )
    END;

-- Some mirrors reformat dates as YYYY-MM-DD (optionally with a time part).
-- Accept both that and the original YYMMDD so staging survives either mirror.
CREATE OR REPLACE MACRO parse_date_flex(s) AS
    CASE
        WHEN clean_text(s) IS NULL THEN NULL
        WHEN clean_text(s) LIKE '____-__-__%'
            THEN CAST(SUBSTR(clean_text(s), 1, 10) AS DATE)
        ELSE parse_yymmdd(SUBSTR(clean_text(s), 1, 6))
    END;

-- ---------- raw layer -------------------------------------------------------
CREATE OR REPLACE VIEW raw_account  AS SELECT * FROM read_csv('data/raw/account.csv',  header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_client   AS SELECT * FROM read_csv('data/raw/client.csv',   header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_disp     AS SELECT * FROM read_csv('data/raw/disp.csv',     header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_order    AS SELECT * FROM read_csv('data/raw/order.csv',    header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_trans    AS SELECT * FROM read_csv('data/raw/trans.csv',    header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_loan     AS SELECT * FROM read_csv('data/raw/loan.csv',     header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_card     AS SELECT * FROM read_csv('data/raw/card.csv',     header = true, auto_detect = true, all_varchar = true);
CREATE OR REPLACE VIEW raw_district AS SELECT * FROM read_csv('data/raw/district.csv', header = true, auto_detect = true, all_varchar = true);

-- ---------- staging: account ------------------------------------------------
CREATE OR REPLACE TABLE stg_account AS
SELECT
    CAST(clean_text(account_id) AS BIGINT)  AS account_id,
    CAST(clean_text(district_id) AS BIGINT) AS branch_district_id,
    CASE clean_text(frequency)
        WHEN 'POPLATEK MESICNE'  THEN 'monthly'
        WHEN 'POPLATEK TYDNE'    THEN 'weekly'
        WHEN 'POPLATEK PO OBRATU' THEN 'after_transaction'
        ELSE LOWER(clean_text(frequency))
    END                                     AS statement_frequency,
    parse_date_flex(date)                      AS opened_date
FROM raw_account;

-- ---------- staging: client -------------------------------------------------
-- birth_number is YYMMDD for men and YY(MM+50)DD for women.
CREATE OR REPLACE TABLE stg_client AS
WITH parsed AS (
    SELECT
        CAST(clean_text(client_id) AS BIGINT)   AS client_id,
        LPAD(clean_text(birth_number), 6, '0')  AS bn,
        CAST(clean_text(district_id) AS BIGINT) AS home_district_id
    FROM raw_client
)
SELECT
    client_id,
    home_district_id,
    CASE WHEN CAST(SUBSTR(bn, 3, 2) AS INTEGER) > 50 THEN 'F' ELSE 'M' END AS gender,
    make_date(
        1900 + CAST(SUBSTR(bn, 1, 2) AS INTEGER),
        CASE WHEN CAST(SUBSTR(bn, 3, 2) AS INTEGER) > 50
             THEN CAST(SUBSTR(bn, 3, 2) AS INTEGER) - 50
             ELSE CAST(SUBSTR(bn, 3, 2) AS INTEGER) END,
        CAST(SUBSTR(bn, 5, 2) AS INTEGER)
    ) AS birth_date
FROM parsed;

-- ---------- staging: disposition (client <-> account rights) ----------------
CREATE OR REPLACE TABLE stg_disp AS
SELECT
    CAST(clean_text(disp_id) AS BIGINT)    AS disp_id,
    CAST(clean_text(client_id) AS BIGINT)  AS client_id,
    CAST(clean_text(account_id) AS BIGINT) AS account_id,
    UPPER(clean_text(type))                AS disp_type  -- OWNER / DISPONENT
FROM raw_disp;

-- ---------- staging: permanent order ----------------------------------------
-- WARNING: this table has NO creation timestamp. Never use it as a landmark
-- feature: an order with k_symbol='UVER' exists *because* a loan was taken.
-- Cross-sectional description only.
CREATE OR REPLACE TABLE stg_order AS
SELECT
    CAST(clean_text(order_id) AS BIGINT)    AS order_id,
    CAST(clean_text(account_id) AS BIGINT)  AS account_id,
    clean_text(bank_to)                     AS bank_to,
    clean_text(account_to)                  AS account_to,
    CAST(clean_text(amount) AS DOUBLE)      AS amount,
    CASE clean_text(k_symbol)
        WHEN 'POJISTNE' THEN 'insurance_payment'
        WHEN 'SIPO'     THEN 'bill_payment'
        WHEN 'LEASING'  THEN 'leasing'
        WHEN 'UVER'     THEN 'loan_payment'
        ELSE LOWER(clean_text(k_symbol))
    END                                     AS order_purpose
FROM raw_order;

-- ---------- staging: transactions -------------------------------------------
-- service_group: purpose (k_symbol) first for bill/insurance/pension/loan,
-- then operation. Bank-initiated rows (interest, fees, sanction interest) get
-- their own groups and are excluded from service breadth downstream.
CREATE OR REPLACE TABLE stg_trans AS
SELECT
    CAST(clean_text(trans_id) AS BIGINT)    AS trans_id,
    CAST(clean_text(account_id) AS BIGINT)  AS account_id,
    parse_date_flex(date)                      AS trans_date,
    CASE clean_text(type)
        WHEN 'PRIJEM' THEN 'credit'
        WHEN 'VYDAJ'  THEN 'debit'
        WHEN 'VYBER'  THEN 'cash_withdrawal'
        ELSE LOWER(clean_text(type))
    END                                     AS trans_type,
    clean_text(operation)                   AS operation_raw,
    clean_text(k_symbol)                    AS k_symbol_raw,
    CASE
        WHEN clean_text(k_symbol) = 'SIPO'         THEN 'bill_payment'
        WHEN clean_text(k_symbol) = 'POJISTNE'     THEN 'insurance_payment'
        WHEN clean_text(k_symbol) = 'DUCHOD'       THEN 'pension_in'
        WHEN clean_text(k_symbol) = 'UVER'         THEN 'loan_payment'
        WHEN clean_text(k_symbol) = 'UROK'         THEN 'interest_credited'
        WHEN clean_text(k_symbol) = 'SANKC. UROK'  THEN 'sanction_interest'
        WHEN clean_text(k_symbol) = 'SLUZBY'       THEN 'statement_fee'
        WHEN clean_text(operation) = 'VKLAD'           THEN 'cash_in'
        WHEN clean_text(operation) = 'PREVOD Z UCTU'   THEN 'transfer_in'
        WHEN clean_text(operation) = 'PREVOD NA UCET'  THEN 'transfer_out'
        WHEN clean_text(operation) = 'VYBER KARTOU'    THEN 'card_withdrawal'
        WHEN clean_text(operation) = 'VYBER'           THEN 'cash_out'
        ELSE 'other_unmapped'
    END                                     AS service_group,
    CAST(clean_text(amount) AS DOUBLE)      AS amount,
    CAST(clean_text(balance) AS DOUBLE)     AS balance_after,
    clean_text(bank)                        AS partner_bank,
    clean_text(account)                     AS partner_account
FROM raw_trans;

-- ---------- staging: loan ----------------------------------------------------
-- status: A finished OK, B finished unpaid, C running OK, D running in debt.
CREATE OR REPLACE TABLE stg_loan AS
SELECT
    CAST(clean_text(loan_id) AS BIGINT)     AS loan_id,
    CAST(clean_text(account_id) AS BIGINT)  AS account_id,
    parse_date_flex(date)                      AS loan_date,
    CAST(clean_text(amount) AS DOUBLE)      AS loan_amount,
    CAST(clean_text(duration) AS INTEGER)   AS duration_months,
    CAST(clean_text(payments) AS DOUBLE)    AS monthly_payment,
    UPPER(clean_text(status))               AS loan_status
FROM raw_loan;

-- ---------- staging: card ----------------------------------------------------
-- Card links to an account through disp. issued may carry a time part in some
-- mirrors; parse_yymmdd reads the first 6 digits of the cleaned value only if
-- the value is exactly YYMMDD -- if DQ checks show NULL issued dates, inspect
-- raw_card.issued format and adjust.
CREATE OR REPLACE TABLE stg_card AS
SELECT
    CAST(clean_text(card_id) AS BIGINT)     AS card_id,
    CAST(clean_text(disp_id) AS BIGINT)     AS disp_id,
    LOWER(clean_text(type))                 AS card_type,  -- junior/classic/gold
    parse_date_flex(issued) AS issued_date
FROM raw_card;

-- ---------- staging: district ------------------------------------------------
-- A1 district code, A2 name, A3 region, A4 inhabitants, A11 avg salary,
-- A12/A13 unemployment 1995/1996 ('?' possible), A15/A16 crimes 1995/1996.
CREATE OR REPLACE TABLE stg_district AS
SELECT
    CAST(clean_text(A1) AS BIGINT)  AS district_id,
    clean_text(A2)                  AS district_name,
    clean_text(A3)                  AS region,
    CAST(clean_text(A4) AS BIGINT)  AS population,
    CAST(clean_text(A11) AS DOUBLE) AS avg_salary,
    CAST(clean_text(A12) AS DOUBLE) AS unemployment_1995,
    CAST(clean_text(A13) AS DOUBLE) AS unemployment_1996,
    CAST(clean_text(A15) AS BIGINT) AS crimes_1995,
    CAST(clean_text(A16) AS BIGINT) AS crimes_1996
FROM raw_district;

-- ---------- dataset bounds (never hard-code the observation window) ----------
CREATE OR REPLACE VIEW dataset_bounds AS
SELECT
    MIN(trans_date) AS data_start,
    MAX(trans_date) AS data_end
FROM stg_trans;

-- ---------- dim_account: one row per account, OWNER demographics -------------
CREATE OR REPLACE TABLE dim_account AS
WITH owner AS (
    SELECT account_id, client_id,
           ROW_NUMBER() OVER (PARTITION BY account_id ORDER BY disp_id) AS rn,
           COUNT(*) OVER (PARTITION BY account_id) AS n_owners
    FROM stg_disp
    WHERE disp_type = 'OWNER'
)
SELECT
    a.account_id,
    a.opened_date,
    a.statement_frequency,
    a.branch_district_id,
    d.district_name   AS branch_district_name,
    d.region          AS branch_region,
    d.avg_salary      AS branch_district_avg_salary,
    o.client_id       AS owner_client_id,
    o.n_owners,
    c.gender          AS owner_gender,
    c.birth_date      AS owner_birth_date,
    CAST(FLOOR(DATE_DIFF('day', c.birth_date, a.opened_date) / 365.25) AS INTEGER)
                      AS owner_age_at_opening,
    CASE
        WHEN c.birth_date IS NULL OR a.opened_date IS NULL THEN 'unknown'
        WHEN CAST(FLOOR(DATE_DIFF('day', c.birth_date, a.opened_date) / 365.25) AS INTEGER) < 25 THEN 'under_25'
        WHEN CAST(FLOOR(DATE_DIFF('day', c.birth_date, a.opened_date) / 365.25) AS INTEGER) < 35 THEN '25_34'
        WHEN CAST(FLOOR(DATE_DIFF('day', c.birth_date, a.opened_date) / 365.25) AS INTEGER) < 50 THEN '35_49'
        ELSE '50_plus'
    END               AS owner_age_band,
    -- Accounts opened on/before the first observed transaction day may have
    -- existed before the window: activation history is not observable.
    (a.opened_date <= (SELECT data_start FROM dataset_bounds)) AS is_left_truncated
FROM stg_account a
LEFT JOIN owner o        ON o.account_id = a.account_id AND o.rn = 1
LEFT JOIN stg_client c   ON c.client_id = o.client_id
LEFT JOIN stg_district d ON d.district_id = a.branch_district_id;

-- ---------- fact transactions ------------------------------------------------
CREATE OR REPLACE TABLE fct_trans AS
SELECT
    t.*,
    a.opened_date,
    DATE_DIFF('day', a.opened_date, t.trans_date) AS days_since_opening,
    (t.service_group NOT IN ('interest_credited', 'sanction_interest',
                             'statement_fee'))
        AS is_customer_initiated,
    (t.service_group NOT IN ('interest_credited', 'sanction_interest',
                             'statement_fee', 'loan_payment', 'other_unmapped'))
        AS counts_toward_breadth
FROM stg_trans t
LEFT JOIN stg_account a ON a.account_id = t.account_id;

-- ---------- product adoption events (loan / card) ----------------------------
CREATE OR REPLACE TABLE product_events AS
SELECT account_id, loan_date AS event_date, 'loan' AS product,
       loan_status AS detail
FROM stg_loan
UNION ALL
SELECT d.account_id, c.issued_date AS event_date, 'card' AS product,
       c.card_type AS detail
FROM stg_card c
JOIN stg_disp d ON d.disp_id = c.disp_id;
