-- ============================================================================
-- 01_data_quality_checks.sql
-- Run after 00_staging_duckdb.sql. Record every result in the README before
-- trusting any analysis number. Expected row counts are the published
-- PKDD'99 sizes; a mismatch means the wrong mirror/version was downloaded.
-- ============================================================================

-- 1) Row counts vs published sizes -------------------------------------------
SELECT 'account'  AS table_name, COUNT(*) AS observed_rows, 4500    AS expected_rows FROM stg_account
UNION ALL SELECT 'client',   COUNT(*), 5369    FROM stg_client
UNION ALL SELECT 'disp',     COUNT(*), 5369    FROM stg_disp
UNION ALL SELECT 'order',    COUNT(*), 6471    FROM stg_order
UNION ALL SELECT 'trans',    COUNT(*), 1056320 FROM stg_trans
UNION ALL SELECT 'loan',     COUNT(*), 682     FROM stg_loan
UNION ALL SELECT 'card',     COUNT(*), 892     FROM stg_card
UNION ALL SELECT 'district', COUNT(*), 77      FROM stg_district;

-- 2) Primary-key duplicates (expect 0 duplicated keys everywhere) -------------
SELECT 'account' AS table_name, COUNT(*) AS duplicated_keys FROM
    (SELECT account_id FROM stg_account GROUP BY 1 HAVING COUNT(*) > 1)
UNION ALL SELECT 'client', COUNT(*) FROM
    (SELECT client_id FROM stg_client GROUP BY 1 HAVING COUNT(*) > 1)
UNION ALL SELECT 'disp', COUNT(*) FROM
    (SELECT disp_id FROM stg_disp GROUP BY 1 HAVING COUNT(*) > 1)
UNION ALL SELECT 'trans', COUNT(*) FROM
    (SELECT trans_id FROM stg_trans GROUP BY 1 HAVING COUNT(*) > 1)
UNION ALL SELECT 'loan', COUNT(*) FROM
    (SELECT loan_id FROM stg_loan GROUP BY 1 HAVING COUNT(*) > 1)
UNION ALL SELECT 'card', COUNT(*) FROM
    (SELECT card_id FROM stg_card GROUP BY 1 HAVING COUNT(*) > 1);

-- 3) Foreign-key orphans (expect 0) -------------------------------------------
SELECT 'trans.account_id' AS fk, COUNT(*) AS orphan_rows
FROM stg_trans t LEFT JOIN stg_account a ON a.account_id = t.account_id
WHERE a.account_id IS NULL
UNION ALL
SELECT 'disp.account_id', COUNT(*)
FROM stg_disp d LEFT JOIN stg_account a ON a.account_id = d.account_id
WHERE a.account_id IS NULL
UNION ALL
SELECT 'disp.client_id', COUNT(*)
FROM stg_disp d LEFT JOIN stg_client c ON c.client_id = d.client_id
WHERE c.client_id IS NULL
UNION ALL
SELECT 'card.disp_id', COUNT(*)
FROM stg_card c LEFT JOIN stg_disp d ON d.disp_id = c.disp_id
WHERE d.disp_id IS NULL
UNION ALL
SELECT 'loan.account_id', COUNT(*)
FROM stg_loan l LEFT JOIN stg_account a ON a.account_id = l.account_id
WHERE a.account_id IS NULL
UNION ALL
SELECT 'order.account_id', COUNT(*)
FROM stg_order o LEFT JOIN stg_account a ON a.account_id = o.account_id
WHERE a.account_id IS NULL;

-- 4) Date parsing and observation window --------------------------------------
SELECT
    (SELECT data_start FROM dataset_bounds)                 AS data_start,
    (SELECT data_end   FROM dataset_bounds)                 AS data_end,
    (SELECT COUNT(*) FROM stg_account WHERE opened_date IS NULL) AS accounts_null_opened_date,
    (SELECT COUNT(*) FROM stg_trans   WHERE trans_date  IS NULL) AS trans_null_date,
    (SELECT COUNT(*) FROM stg_loan    WHERE loan_date   IS NULL) AS loans_null_date,
    (SELECT COUNT(*) FROM stg_card    WHERE issued_date IS NULL) AS cards_null_issued_date,
    (SELECT MIN(opened_date) FROM stg_account)              AS earliest_opened,
    (SELECT MAX(opened_date) FROM stg_account)              AS latest_opened;

-- 5) Left truncation: accounts opened on/before the first observed day --------
SELECT
    COUNT(*)                                                        AS accounts,
    SUM(CASE WHEN is_left_truncated THEN 1 ELSE 0 END)              AS left_truncated_accounts,
    ROUND(AVG(CASE WHEN is_left_truncated THEN 1.0 ELSE 0 END), 4)  AS left_truncated_share
FROM dim_account;

-- Account openings by year (watch for a spike at the window start).
SELECT EXTRACT(YEAR FROM opened_date) AS opened_year, COUNT(*) AS accounts
FROM stg_account GROUP BY 1 ORDER BY 1;

-- 6) Transactions before account opening (expect 0; investigate any hit) ------
SELECT COUNT(*) AS trans_before_opening
FROM fct_trans WHERE days_since_opening < 0;

-- 7) Unmapped Czech codes -- extend the mapping in 00 before analysing --------
SELECT operation_raw, k_symbol_raw, COUNT(*) AS rows_unmapped
FROM stg_trans
WHERE service_group = 'other_unmapped'
GROUP BY 1, 2 ORDER BY 3 DESC;

SELECT trans_type, COUNT(*) AS rows_n FROM stg_trans GROUP BY 1 ORDER BY 2 DESC;
SELECT service_group, COUNT(*) AS rows_n,
       ROUND(COUNT(*) * 1.0 / SUM(COUNT(*)) OVER (), 4) AS share
FROM stg_trans GROUP BY 1 ORDER BY 2 DESC;

-- 8) OWNER structure: dim_account assumes one owner per account ---------------
SELECT n_owners, COUNT(*) AS accounts
FROM dim_account GROUP BY 1 ORDER BY 1;

SELECT COUNT(*) AS accounts_without_owner
FROM dim_account WHERE owner_client_id IS NULL;

-- 9) Balance sanity ------------------------------------------------------------
SELECT
    COUNT(*)                                                     AS trans_rows,
    SUM(CASE WHEN balance_after < 0 THEN 1 ELSE 0 END)           AS negative_balance_rows,
    ROUND(AVG(CASE WHEN balance_after < 0 THEN 1.0 ELSE 0 END), 4) AS negative_balance_share,
    SUM(CASE WHEN amount <= 0 THEN 1 ELSE 0 END)                 AS nonpositive_amount_rows,
    MIN(amount) AS min_amount, MAX(amount) AS max_amount
FROM stg_trans;

-- 10) Product event sanity ------------------------------------------------------
SELECT product, COUNT(*) AS events, MIN(event_date) AS earliest, MAX(event_date) AS latest,
       SUM(CASE WHEN event_date IS NULL THEN 1 ELSE 0 END) AS null_dates
FROM product_events GROUP BY 1;

SELECT loan_status, COUNT(*) AS loans FROM stg_loan GROUP BY 1 ORDER BY 1;
SELECT card_type, COUNT(*) AS cards FROM stg_card GROUP BY 1 ORDER BY 2 DESC;

-- Accounts with more than one loan (published note: at most one per account).
SELECT COUNT(*) AS accounts_with_multiple_loans FROM
    (SELECT account_id FROM stg_loan GROUP BY 1 HAVING COUNT(*) > 1);

-- 11) Pre-opening product events (expect 0; investigate any hit) -------------
SELECT
    p.product,
    COUNT(*) AS total_events,
    SUM(CASE WHEN DATE_DIFF('day', a.opened_date, p.event_date) < 0 THEN 1 ELSE 0 END)
        AS pre_opening_events,
    SUM(CASE WHEN DATE_DIFF('day', a.opened_date, p.event_date) < 0
              AND NOT a.is_left_truncated THEN 1 ELSE 0 END)
        AS pre_opening_non_left_truncated
FROM product_events p
JOIN dim_account a ON a.account_id = p.account_id
GROUP BY 1
ORDER BY 1;

-- 12) Bank-initiated transaction share (overall and account-month level) ------
SELECT
    COUNT(*) AS total_trans_rows,
    SUM(CASE WHEN is_customer_initiated = FALSE THEN 1 ELSE 0 END)
        AS bank_initiated_rows,
    ROUND(AVG(CASE WHEN is_customer_initiated = FALSE THEN 1.0 ELSE 0 END), 4)
        AS bank_initiated_share
FROM fct_trans;

WITH account_months AS (
    SELECT
        account_id,
        DATE_TRUNC('month', trans_date) AS trans_month,
        COUNT(*) AS total_rows,
        SUM(CASE WHEN is_customer_initiated THEN 1 ELSE 0 END) AS customer_rows
    FROM fct_trans
    GROUP BY 1, 2
)
SELECT
    COUNT(*) AS total_account_months,
    SUM(CASE WHEN customer_rows = 0 THEN 1 ELSE 0 END)
        AS bank_only_account_months,
    ROUND(AVG(CASE WHEN customer_rows = 0 THEN 1.0 ELSE 0 END), 4)
        AS bank_only_account_month_share
FROM account_months;
