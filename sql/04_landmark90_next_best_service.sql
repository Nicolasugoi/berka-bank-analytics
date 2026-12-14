-- ============================================================================
-- 04_landmark90_next_best_service.sql
-- Landmark design: features from days 0-90 after opening, outcomes from
-- days 91-455. Eligibility: not left-truncated, full 455-day window
-- observable, and NO loan/card in the first 90 days (early adopters are
-- analysed separately, they cannot "adopt" again in the outcome window).
-- The permanent-order table is deliberately absent: it has no timestamp and
-- would leak future product adoption into the features.
-- ============================================================================

CREATE OR REPLACE TABLE landmark90 AS
WITH eligible AS (
    SELECT a.*
    FROM dim_account a, dataset_bounds b
    WHERE NOT a.is_left_truncated
      AND a.opened_date + INTERVAL 455 DAY <= b.data_end
      AND NOT EXISTS (
            SELECT 1 FROM product_events p
            WHERE p.account_id = a.account_id
              AND DATE_DIFF('day', a.opened_date, p.event_date) <= 90
          )
),
features AS (
    SELECT
        account_id,
        SUM(CASE WHEN is_customer_initiated THEN 1 ELSE 0 END) AS txn_count_90d,
        COUNT(DISTINCT CASE WHEN is_customer_initiated THEN trans_date END)
            AS active_days_90d,
        COUNT(DISTINCT CASE WHEN counts_toward_breadth THEN service_group END)
            AS breadth_90d,
        MAX(CASE WHEN service_group = 'bill_payment' THEN 1 ELSE 0 END)
            AS has_bill_payment_90d,
        MAX(CASE WHEN service_group = 'insurance_payment' THEN 1 ELSE 0 END)
            AS has_insurance_90d,
        MAX(CASE WHEN service_group = 'transfer_in' THEN 1 ELSE 0 END)
            AS has_transfer_in_90d,
        MAX(CASE WHEN service_group = 'transfer_out' THEN 1 ELSE 0 END)
            AS has_transfer_out_90d,
        MAX(CASE WHEN service_group = 'card_withdrawal' THEN 1 ELSE 0 END)
            AS has_card_withdrawal_90d,
        SUM(CASE WHEN trans_type = 'credit' AND is_customer_initiated
                 THEN amount ELSE 0 END) AS credit_amount_90d,
        SUM(CASE WHEN trans_type IN ('debit', 'cash_withdrawal')
                  AND is_customer_initiated
                 THEN amount ELSE 0 END) AS debit_amount_90d,
        COUNT(DISTINCT CASE WHEN trans_type = 'credit' AND is_customer_initiated
                            THEN DATE_TRUNC('month', trans_date) END)
            AS credit_months_90d,
        AVG(balance_after) AS avg_balance_90d,
        MIN(balance_after) AS min_balance_90d,
        AVG(CASE WHEN balance_after < 0 THEN 1.0 ELSE 0 END)
            AS negative_balance_share_90d,
        MAX(CASE WHEN service_group = 'sanction_interest' THEN 1 ELSE 0 END)
            AS has_sanction_interest_90d
    FROM fct_trans
    WHERE days_since_opening BETWEEN 0 AND 90
    GROUP BY 1
),
outcomes AS (
    SELECT
        e.account_id,
        MAX(CASE WHEN p.product = 'loan' THEN 1 ELSE 0 END) AS adopted_loan,
        MAX(CASE WHEN p.product = 'card' THEN 1 ELSE 0 END) AS adopted_card,
        MAX(CASE WHEN p.product IS NOT NULL THEN 1 ELSE 0 END)
            AS adopted_any_product
    FROM eligible e
    LEFT JOIN product_events p
        ON p.account_id = e.account_id
       AND DATE_DIFF('day', e.opened_date, p.event_date) BETWEEN 91 AND 455
    GROUP BY 1
),
engagement AS (
    SELECT account_id,
           COUNT(DISTINCT DATE_TRUNC('month', trans_date))
               AS active_months_4_12_approx
    FROM fct_trans
    WHERE days_since_opening BETWEEN 91 AND 365
      AND is_customer_initiated
    GROUP BY 1
)
SELECT
    e.account_id,
    e.opened_date,
    EXTRACT(YEAR FROM e.opened_date) AS cohort_year,
    e.owner_age_band,
    e.owner_gender,
    e.statement_frequency,
    e.branch_district_avg_salary,
    COALESCE(f.txn_count_90d, 0)            AS txn_count_90d,
    COALESCE(f.active_days_90d, 0)          AS active_days_90d,
    COALESCE(f.breadth_90d, 0)              AS breadth_90d,
    COALESCE(f.has_bill_payment_90d, 0)     AS has_bill_payment_90d,
    COALESCE(f.has_insurance_90d, 0)        AS has_insurance_90d,
    COALESCE(f.has_transfer_in_90d, 0)      AS has_transfer_in_90d,
    COALESCE(f.has_transfer_out_90d, 0)     AS has_transfer_out_90d,
    COALESCE(f.has_card_withdrawal_90d, 0)  AS has_card_withdrawal_90d,
    COALESCE(f.credit_amount_90d, 0)        AS credit_amount_90d,
    COALESCE(f.debit_amount_90d, 0)         AS debit_amount_90d,
    COALESCE(f.credit_months_90d, 0)        AS credit_months_90d,
    f.avg_balance_90d,
    f.min_balance_90d,
    COALESCE(f.negative_balance_share_90d, 0) AS negative_balance_share_90d,
    COALESCE(f.has_sanction_interest_90d, 0)  AS has_sanction_interest_90d,
    -- Transparent rule-based priority score (explainable in an interview;
    -- weights are a starting hypothesis, validate against adoption below).
    (CASE WHEN COALESCE(f.breadth_90d, 0) >= 3 THEN 2
          WHEN COALESCE(f.breadth_90d, 0) = 2 THEN 1 ELSE 0 END)
    + COALESCE(f.has_bill_payment_90d, 0)
    + (CASE WHEN COALESCE(f.credit_months_90d, 0) >= 3 THEN 1 ELSE 0 END)
    + (CASE WHEN COALESCE(f.active_days_90d, 0) >= 10 THEN 1 ELSE 0 END)
    - (CASE WHEN COALESCE(f.negative_balance_share_90d, 0) > 0.10 THEN 2 ELSE 0 END)
    - COALESCE(f.has_sanction_interest_90d, 0)
        AS priority_score,
    o.adopted_loan,
    o.adopted_card,
    o.adopted_any_product,
    COALESCE(g.active_months_4_12_approx, 0) AS active_months_4_12_approx
FROM eligible e
LEFT JOIN features f   ON f.account_id = e.account_id
LEFT JOIN outcomes o   ON o.account_id = e.account_id
LEFT JOIN engagement g ON g.account_id = e.account_id;

-- 1) Base rates (always report n: loan/card adoption is sparse) ---------------
SELECT
    COUNT(*) AS landmark_accounts,
    SUM(adopted_any_product) AS adopted_any,
    ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
    SUM(adopted_loan) AS adopted_loan,
    ROUND(AVG(adopted_loan * 1.0), 4) AS adoption_rate_loan,
    SUM(adopted_card) AS adopted_card,
    ROUND(AVG(adopted_card * 1.0), 4) AS adoption_rate_card,
    ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
FROM landmark90;

-- 2) Adoption by early breadth bucket ------------------------------------------
SELECT
    CASE WHEN breadth_90d >= 3 THEN '3_plus'
         ELSE CAST(breadth_90d AS VARCHAR) END AS breadth_90d_bucket,
    COUNT(*) AS accounts,
    SUM(adopted_any_product) AS adopted_any,
    ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
    ROUND(AVG(adopted_loan * 1.0), 4) AS adoption_rate_loan,
    ROUND(AVG(adopted_card * 1.0), 4) AS adoption_rate_card,
    ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
FROM landmark90 GROUP BY 1 ORDER BY 1;

-- 3) Adoption by rule segment ----------------------------------------------------
-- Segments are mutually exclusive by construction (first match wins).
WITH segmented AS (
    SELECT *,
        CASE
            WHEN negative_balance_share_90d > 0.10 OR has_sanction_interest_90d = 1
                THEN 'D_distressed_exclude_from_credit'
            WHEN breadth_90d >= 3 AND credit_months_90d >= 3
                THEN 'A_broad_and_regular_inflow'
            WHEN has_bill_payment_90d = 1 OR has_insurance_90d = 1
                THEN 'B_recurring_bill_payer'
            WHEN breadth_90d <= 1
                THEN 'C_single_service'
            ELSE 'E_other'
        END AS segment
    FROM landmark90
)
SELECT segment,
       COUNT(*) AS accounts,
       ROUND(COUNT(*) * 1.0 / SUM(COUNT(*)) OVER (), 4) AS share_of_landmark,
       SUM(adopted_any_product) AS adopted_any,
       ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
       ROUND(AVG(adopted_any_product * 1.0)
             / NULLIF((SELECT AVG(adopted_any_product * 1.0) FROM landmark90), 0), 2)
           AS lift_vs_base,
       ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
FROM segmented GROUP BY 1 ORDER BY 1;

-- 4) Does the transparent priority score rank adoption? -------------------------
SELECT priority_score,
       COUNT(*) AS accounts,
       SUM(adopted_any_product) AS adopted_any,
       ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
       ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
FROM landmark90 GROUP BY 1 ORDER BY 1;

-- 5) Stability by cohort year (guards against one odd year driving the story) ---
SELECT cohort_year,
       COUNT(*) AS accounts,
       ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
       ROUND(AVG(CASE WHEN breadth_90d >= 3 THEN 1.0 ELSE 0 END), 4)
           AS breadth_3plus_share
FROM landmark90 GROUP BY 1 ORDER BY 1;

-- 6) Mutually exclusive 4,500-account reconciliation waterfall ----------------
-- Order: 1_left_truncated -> 2_right_censored_455d -> 3_early_adopter_le_90d -> 4_landmark_eligible.
-- Verifies SUM(accounts) = 4,500 and 4_landmark_eligible matches COUNT(*) FROM landmark90.
WITH stages(waterfall_stage) AS (
    VALUES
        ('1_left_truncated'),
        ('2_right_censored_455d'),
        ('3_early_adopter_le_90d'),
        ('4_landmark_eligible')
),
classified AS (
    SELECT
        a.account_id,
        CASE
            WHEN a.is_left_truncated THEN '1_left_truncated'
            WHEN a.opened_date + INTERVAL 455 DAY > b.data_end THEN '2_right_censored_455d'
            WHEN EXISTS (
                SELECT 1 FROM product_events p
                WHERE p.account_id = a.account_id
                  AND DATE_DIFF('day', a.opened_date, p.event_date) <= 90
            ) THEN '3_early_adopter_le_90d'
            ELSE '4_landmark_eligible'
        END AS waterfall_stage
    FROM dim_account a, dataset_bounds b
)
SELECT
    s.waterfall_stage,
    COUNT(c.account_id) AS accounts,
    ROUND(COUNT(c.account_id) * 1.0 / NULLIF(SUM(COUNT(c.account_id)) OVER (), 0), 4)
        AS share_of_total,
    SUM(COUNT(c.account_id)) OVER () AS total_accounts_check
FROM stages s
LEFT JOIN classified c ON c.waterfall_stage = s.waterfall_stage
GROUP BY 1
ORDER BY 1;
