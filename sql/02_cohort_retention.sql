-- ============================================================================
-- 02_cohort_retention.sql
-- Cohort active rate by months since opening, with per-month censoring:
-- an account only enters the denominator for month k if month k is fully
-- inside the observation window. Left-truncated accounts are excluded from
-- the headline cohort (their true opening/activation is unobserved).
-- "Active" = at least one customer-initiated transaction in the month
-- (excludes bank-initiated interest/fees). This is NOT churn: the dataset has
-- no account-closure date.
-- ============================================================================

-- 1) Cohort x month-index active rate (M0..M12) -------------------------------
WITH eligible AS (
    SELECT account_id, opened_date,
           DATE_TRUNC('month', opened_date) AS cohort_month
    FROM dim_account
    WHERE NOT is_left_truncated
),
month_index AS (
    SELECT UNNEST(GENERATE_SERIES(0, 12)) AS k
),
grid AS (
    SELECT
        e.account_id,
        e.cohort_month,
        m.k AS month_index,
        e.opened_date + INTERVAL (m.k) MONTH     AS window_start,
        e.opened_date + INTERVAL (m.k + 1) MONTH AS window_end
    FROM eligible e CROSS JOIN month_index m
),
observable AS (
    SELECT g.*
    FROM grid g, dataset_bounds b
    WHERE g.window_end - INTERVAL 1 DAY <= b.data_end
),
activity AS (
    SELECT
        o.cohort_month,
        o.month_index,
        o.account_id,
        MAX(CASE WHEN t.trans_id IS NOT NULL THEN 1 ELSE 0 END) AS is_active
    FROM observable o
    LEFT JOIN fct_trans t
        ON t.account_id = o.account_id
       AND t.trans_date >= o.window_start
       AND t.trans_date <  o.window_end
       AND t.is_customer_initiated
    GROUP BY 1, 2, 3
)
SELECT
    cohort_month,
    month_index,
    COUNT(*)                    AS eligible_accounts,
    SUM(is_active)              AS active_accounts,
    ROUND(AVG(is_active * 1.0), 4) AS active_rate
FROM activity
GROUP BY 1, 2
ORDER BY 1, 2;

-- 2) Pooled active rate by month index (all cohorts, censoring-safe) ----------
WITH eligible AS (
    SELECT account_id, opened_date
    FROM dim_account WHERE NOT is_left_truncated
),
month_index AS (SELECT UNNEST(GENERATE_SERIES(0, 12)) AS k),
grid AS (
    SELECT e.account_id, m.k AS month_index,
           e.opened_date + INTERVAL (m.k) MONTH     AS window_start,
           e.opened_date + INTERVAL (m.k + 1) MONTH AS window_end
    FROM eligible e CROSS JOIN month_index m
),
observable AS (
    SELECT g.* FROM grid g, dataset_bounds b
    WHERE g.window_end - INTERVAL 1 DAY <= b.data_end
),
activity AS (
    SELECT o.month_index, o.account_id,
           MAX(CASE WHEN t.trans_id IS NOT NULL THEN 1 ELSE 0 END) AS is_active
    FROM observable o
    LEFT JOIN fct_trans t
        ON t.account_id = o.account_id
       AND t.trans_date >= o.window_start
       AND t.trans_date <  o.window_end
       AND t.is_customer_initiated
    GROUP BY 1, 2
)
SELECT month_index,
       COUNT(*) AS eligible_accounts,
       SUM(is_active) AS active_accounts,
       ROUND(AVG(is_active * 1.0), 4) AS active_rate
FROM activity GROUP BY 1 ORDER BY 1;

-- 3) Calendar view: new accounts, active accounts, transactions per month -----
-- Note: active_accounts / transactions reflect all fct_trans rows; customer_*
-- columns filter on is_customer_initiated.
WITH months AS (
    SELECT DATE_TRUNC('month', trans_date) AS calendar_month,
           COUNT(DISTINCT account_id) AS active_accounts,
           COUNT(*) AS transactions,
           COUNT(DISTINCT CASE WHEN is_customer_initiated THEN account_id END)
               AS customer_active_accounts,
           SUM(CASE WHEN is_customer_initiated THEN 1 ELSE 0 END)
               AS customer_transactions
    FROM fct_trans GROUP BY 1
),
new_accounts AS (
    SELECT DATE_TRUNC('month', opened_date) AS calendar_month,
           COUNT(*) AS new_accounts,
           SUM(CASE WHEN is_left_truncated THEN 1 ELSE 0 END) AS of_which_left_truncated
    FROM dim_account GROUP BY 1
)
SELECT
    COALESCE(m.calendar_month, n.calendar_month) AS calendar_month,
    n.new_accounts,
    n.of_which_left_truncated,
    m.active_accounts,
    m.transactions,
    m.customer_active_accounts,
    m.customer_transactions
FROM months m
FULL OUTER JOIN new_accounts n ON n.calendar_month = m.calendar_month
ORDER BY 1;

-- 4) Dormancy at end of data, by early service breadth ------------------------
-- Breadth uses days 0-90 and excludes loan_payment / bank-initiated groups.
-- Dormancy denominator: accounts old enough to be observable for 180 days
-- of silence before data_end. Dormancy is not churn.
WITH breadth_90 AS (
    SELECT account_id,
           COUNT(DISTINCT CASE WHEN counts_toward_breadth THEN service_group END)
               AS breadth_90d
    FROM fct_trans
    WHERE days_since_opening BETWEEN 0 AND 90
    GROUP BY 1
),
last_activity AS (
    SELECT account_id, MAX(trans_date) AS last_trans_date
    FROM fct_trans
    WHERE is_customer_initiated
    GROUP BY 1
)
SELECT
    CASE WHEN COALESCE(b.breadth_90d, 0) >= 3 THEN '3_plus'
         ELSE CAST(COALESCE(b.breadth_90d, 0) AS VARCHAR) END AS breadth_90d_bucket,
    COUNT(*) AS accounts,
    SUM(CASE WHEN l.last_trans_date IS NULL
               OR DATE_DIFF('day', l.last_trans_date, (SELECT data_end FROM dataset_bounds)) >= 180
             THEN 1 ELSE 0 END) AS dormant_180d_accounts,
    ROUND(AVG(CASE WHEN l.last_trans_date IS NULL
               OR DATE_DIFF('day', l.last_trans_date, (SELECT data_end FROM dataset_bounds)) >= 180
             THEN 1.0 ELSE 0 END), 4) AS dormant_180d_rate
FROM dim_account a
LEFT JOIN breadth_90 b    ON b.account_id = a.account_id
LEFT JOIN last_activity l ON l.account_id = a.account_id
WHERE NOT a.is_left_truncated
  AND a.opened_date + INTERVAL 270 DAY <= (SELECT data_end FROM dataset_bounds)
GROUP BY 1
ORDER BY 1;

-- 5) Sensitivity: M0-M12 pooled active rate (all txns & left-truncated included)
WITH month_index AS (
    SELECT UNNEST(GENERATE_SERIES(0, 12)) AS k
),
grid AS (
    SELECT
        a.account_id,
        a.is_left_truncated,
        m.k AS month_index,
        a.opened_date + INTERVAL (m.k) MONTH     AS window_start,
        a.opened_date + INTERVAL (m.k + 1) MONTH AS window_end
    FROM dim_account a
    CROSS JOIN month_index m
),
observable AS (
    SELECT g.*
    FROM grid g, dataset_bounds b
    WHERE g.window_end - INTERVAL 1 DAY <= b.data_end
),
activity AS (
    SELECT
        o.month_index,
        o.account_id,
        o.is_left_truncated,
        MAX(CASE WHEN t.trans_id IS NOT NULL AND t.is_customer_initiated THEN 1 ELSE 0 END)
            AS active_cust,
        MAX(CASE WHEN t.trans_id IS NOT NULL THEN 1 ELSE 0 END)
            AS active_all
    FROM observable o
    LEFT JOIN fct_trans t
        ON t.account_id = o.account_id
       AND t.trans_date >= o.window_start
       AND t.trans_date <  o.window_end
    GROUP BY 1, 2, 3
)
SELECT
    month_index,
    SUM(CASE WHEN NOT is_left_truncated THEN 1 ELSE 0 END) AS n_non_trunc,
    ROUND(AVG(CASE WHEN NOT is_left_truncated THEN active_cust * 1.0 END), 4)
        AS headline_cust_non_trunc,
    ROUND(AVG(CASE WHEN NOT is_left_truncated THEN active_all * 1.0 END), 4)
        AS sens_all_txns_non_trunc,
    COUNT(*) AS n_incl_trunc,
    ROUND(AVG(active_cust * 1.0), 4) AS sens_cust_incl_trunc,
    ROUND(AVG(active_all * 1.0), 4)  AS sens_all_txns_incl_trunc
FROM activity
GROUP BY 1
ORDER BY 1;

-- Sensitivity (5b): 180-day dormancy comparing all txns & left-truncated included
WITH last_cust AS (
    SELECT account_id, MAX(trans_date) AS last_cust_date
    FROM fct_trans WHERE is_customer_initiated GROUP BY 1
),
last_all AS (
    SELECT account_id, MAX(trans_date) AS last_all_date
    FROM fct_trans GROUP BY 1
),
eligible_dormancy AS (
    SELECT
        a.account_id,
        a.is_left_truncated,
        (lc.last_cust_date IS NULL OR DATE_DIFF('day', lc.last_cust_date, b.data_end) >= 180)
            AS dormant_cust,
        (la.last_all_date IS NULL OR DATE_DIFF('day', la.last_all_date, b.data_end) >= 180)
            AS dormant_all
    FROM dim_account a
    CROSS JOIN dataset_bounds b
    LEFT JOIN last_cust lc ON lc.account_id = a.account_id
    LEFT JOIN last_all  la ON la.account_id = a.account_id
    WHERE a.opened_date + INTERVAL 270 DAY <= b.data_end
)
SELECT
    '1_headline_cust_non_trunc' AS definition,
    COUNT(*) AS accounts,
    SUM(CASE WHEN dormant_cust THEN 1 ELSE 0 END) AS dormant_180d_accounts,
    ROUND(AVG(CASE WHEN dormant_cust THEN 1.0 ELSE 0 END), 4) AS dormant_180d_rate
FROM eligible_dormancy WHERE NOT is_left_truncated
UNION ALL
SELECT
    '2_sens_all_txns_non_trunc',
    COUNT(*),
    SUM(CASE WHEN dormant_all THEN 1 ELSE 0 END),
    ROUND(AVG(CASE WHEN dormant_all THEN 1.0 ELSE 0 END), 4)
FROM eligible_dormancy WHERE NOT is_left_truncated
UNION ALL
SELECT
    '3_sens_cust_incl_trunc',
    COUNT(*),
    SUM(CASE WHEN dormant_cust THEN 1 ELSE 0 END),
    ROUND(AVG(CASE WHEN dormant_cust THEN 1.0 ELSE 0 END), 4)
FROM eligible_dormancy
UNION ALL
SELECT
    '4_sens_all_txns_incl_trunc',
    COUNT(*),
    SUM(CASE WHEN dormant_all THEN 1 ELSE 0 END),
    ROUND(AVG(CASE WHEN dormant_all THEN 1.0 ELSE 0 END), 4)
FROM eligible_dormancy
ORDER BY 1;
