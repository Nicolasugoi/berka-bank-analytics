-- ============================================================================
-- 03_funnel_service_breadth.sql
-- Activation funnel, time-to-first-event, early service breadth vs later
-- engagement, and first -> second service-group transitions.
-- Population: non-left-truncated accounts with a fully observable 365-day
-- window, so every funnel step shares one honest denominator.
-- ============================================================================

-- Shared population + per-account first events (materialised for reuse) -------
CREATE OR REPLACE TABLE funnel_base AS
WITH eligible AS (
    SELECT a.*
    FROM dim_account a, dataset_bounds b
    WHERE NOT a.is_left_truncated
      AND a.opened_date + INTERVAL 365 DAY <= b.data_end
),
first_events AS (
    SELECT
        account_id,
        MIN(CASE WHEN trans_type = 'credit' AND is_customer_initiated
                 THEN days_since_opening END)
            AS days_to_first_credit,
        MIN(CASE WHEN service_group IN ('transfer_out', 'bill_payment',
                                        'insurance_payment', 'cash_out',
                                        'card_withdrawal')
                 THEN days_since_opening END)
            AS days_to_first_payment,
        COUNT(DISTINCT CASE WHEN days_since_opening BETWEEN 0 AND 90
                             AND counts_toward_breadth THEN service_group END)
            AS breadth_90d,
        COUNT(DISTINCT CASE WHEN days_since_opening BETWEEN 91 AND 365
                             AND is_customer_initiated
                            THEN DATE_TRUNC('month', trans_date) END)
            AS active_months_4_12_approx
    FROM fct_trans
    WHERE days_since_opening >= 0
    GROUP BY 1
),
first_product AS (
    SELECT p.account_id, MIN(DATE_DIFF('day', a.opened_date, p.event_date))
               AS days_to_first_product
    FROM product_events p
    JOIN eligible a ON a.account_id = p.account_id
    GROUP BY 1
)
SELECT
    e.account_id,
    e.opened_date,
    e.owner_age_band,
    e.statement_frequency,
    f.days_to_first_credit,
    f.days_to_first_payment,
    COALESCE(f.breadth_90d, 0) AS breadth_90d,
    COALESCE(f.active_months_4_12_approx, 0) AS active_months_4_12_approx,
    p.days_to_first_product
FROM eligible e
LEFT JOIN first_events f  ON f.account_id = e.account_id
LEFT JOIN first_product p ON p.account_id = e.account_id;

-- NOTE on active_months_4_12_approx: calendar months touched in days 91-365.
-- It is an engagement proxy (max 10), not 9 exact account-months; the exact
-- account-month version is the cohort grid in 02_cohort_retention.sql.

-- 1) Activation funnel (one denominator) ---------------------------------------
SELECT
    COUNT(*) AS eligible_accounts,
    SUM(CASE WHEN days_to_first_credit <= 30 THEN 1 ELSE 0 END)
        AS first_credit_30d,
    ROUND(AVG(CASE WHEN days_to_first_credit <= 30 THEN 1.0 ELSE 0 END), 4)
        AS first_credit_30d_rate,
    SUM(CASE WHEN days_to_first_payment <= 30 THEN 1 ELSE 0 END)
        AS first_payment_30d,
    ROUND(AVG(CASE WHEN days_to_first_payment <= 30 THEN 1.0 ELSE 0 END), 4)
        AS first_payment_30d_rate,
    SUM(CASE WHEN breadth_90d >= 2 THEN 1 ELSE 0 END) AS breadth_2plus_90d,
    ROUND(AVG(CASE WHEN breadth_90d >= 2 THEN 1.0 ELSE 0 END), 4)
        AS breadth_2plus_90d_rate,
    SUM(CASE WHEN breadth_90d >= 3 THEN 1 ELSE 0 END) AS breadth_3plus_90d,
    ROUND(AVG(CASE WHEN breadth_90d >= 3 THEN 1.0 ELSE 0 END), 4)
        AS breadth_3plus_90d_rate,
    SUM(CASE WHEN days_to_first_product BETWEEN 0 AND 365 THEN 1 ELSE 0 END)
        AS second_product_365d,
    ROUND(AVG(CASE WHEN days_to_first_product BETWEEN 0 AND 365
                   THEN 1.0 ELSE 0 END), 4) AS second_product_365d_rate,
    SUM(CASE WHEN days_to_first_credit IS NULL THEN 1 ELSE 0 END)
        AS never_credited_365d_plus
FROM funnel_base;

-- 2) Time to first credit / payment (only among accounts that did it) ---------
-- Always report next to the funnel rates above: medians alone hide the
-- accounts that never activated (survivorship bias).
SELECT
    'first_credit' AS event,
    COUNT(days_to_first_credit) AS accounts_with_event,
    QUANTILE_CONT(days_to_first_credit, 0.25) AS p25_days,
    QUANTILE_CONT(days_to_first_credit, 0.50) AS median_days,
    QUANTILE_CONT(days_to_first_credit, 0.75) AS p75_days
FROM funnel_base
UNION ALL
SELECT
    'first_payment',
    COUNT(days_to_first_payment),
    QUANTILE_CONT(days_to_first_payment, 0.25),
    QUANTILE_CONT(days_to_first_payment, 0.50),
    QUANTILE_CONT(days_to_first_payment, 0.75)
FROM funnel_base;

-- 3) Early breadth vs later engagement -----------------------------------------
SELECT
    CASE WHEN breadth_90d >= 3 THEN '3_plus'
         ELSE CAST(breadth_90d AS VARCHAR) END AS breadth_90d_bucket,
    COUNT(*) AS accounts,
    ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12,
    SUM(CASE WHEN days_to_first_product BETWEEN 91 AND 365 THEN 1 ELSE 0 END)
        AS adopted_91_365_accounts,
    ROUND(AVG(CASE WHEN days_to_first_product BETWEEN 91 AND 365
                   THEN 1.0 ELSE 0 END), 4) AS product_adoption_91_365_rate
FROM funnel_base
GROUP BY 1 ORDER BY 1;

-- 4) Funnel cuts: age band and statement frequency ------------------------------
SELECT owner_age_band, COUNT(*) AS accounts,
       ROUND(AVG(CASE WHEN days_to_first_credit <= 30 THEN 1.0 ELSE 0 END), 4)
           AS first_credit_30d_rate,
       ROUND(AVG(CASE WHEN breadth_90d >= 2 THEN 1.0 ELSE 0 END), 4)
           AS breadth_2plus_90d_rate,
       ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
FROM funnel_base GROUP BY 1 ORDER BY 1;

SELECT statement_frequency, COUNT(*) AS accounts,
       ROUND(AVG(CASE WHEN days_to_first_credit <= 30 THEN 1.0 ELSE 0 END), 4)
           AS first_credit_30d_rate,
       ROUND(AVG(CASE WHEN breadth_90d >= 2 THEN 1.0 ELSE 0 END), 4)
           AS breadth_2plus_90d_rate,
       ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
FROM funnel_base GROUP BY 1 ORDER BY 2 DESC;

-- 5) First service group -> second distinct service group ----------------------
-- First occurrence date per (account, group) within 365 days; ties on the
-- same day are broken alphabetically and should be footnoted as such.
WITH group_first_seen AS (
    SELECT t.account_id, t.service_group,
           MIN(t.days_since_opening) AS first_day
    FROM fct_trans t
    JOIN funnel_base f ON f.account_id = t.account_id
    WHERE t.counts_toward_breadth
      AND t.days_since_opening BETWEEN 0 AND 365
    GROUP BY 1, 2
),
ranked AS (
    SELECT *,
           ROW_NUMBER() OVER (PARTITION BY account_id
                              ORDER BY first_day, service_group) AS rn
    FROM group_first_seen
),
pairs AS (
    SELECT a.account_id,
           a.service_group AS first_group,
           b.service_group AS second_group,
           b.first_day - a.first_day AS days_between
    FROM ranked a
    LEFT JOIN ranked b ON b.account_id = a.account_id AND b.rn = 2
    WHERE a.rn = 1
)
SELECT
    first_group,
    COUNT(*) AS accounts,
    SUM(CASE WHEN second_group IS NOT NULL THEN 1 ELSE 0 END)
        AS reached_second_group,
    ROUND(AVG(CASE WHEN second_group IS NOT NULL THEN 1.0 ELSE 0 END), 4)
        AS reached_second_group_rate,
    QUANTILE_CONT(days_between, 0.5) AS median_days_to_second_group
FROM pairs GROUP BY 1 ORDER BY 2 DESC;

-- Full transition matrix (counts + share within first group).
WITH group_first_seen AS (
    SELECT t.account_id, t.service_group,
           MIN(t.days_since_opening) AS first_day
    FROM fct_trans t
    JOIN funnel_base f ON f.account_id = t.account_id
    WHERE t.counts_toward_breadth
      AND t.days_since_opening BETWEEN 0 AND 365
    GROUP BY 1, 2
),
ranked AS (
    SELECT *,
           ROW_NUMBER() OVER (PARTITION BY account_id
                              ORDER BY first_day, service_group) AS rn
    FROM group_first_seen
),
pairs AS (
    SELECT a.service_group AS first_group, b.service_group AS second_group
    FROM ranked a
    JOIN ranked b ON b.account_id = a.account_id AND b.rn = 2
    WHERE a.rn = 1
)
SELECT first_group, second_group, COUNT(*) AS accounts,
       ROUND(COUNT(*) * 1.0 / SUM(COUNT(*)) OVER (PARTITION BY first_group), 4)
           AS share_within_first_group
FROM pairs GROUP BY 1, 2 ORDER BY 1, 3 DESC;
