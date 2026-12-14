-- ============================================================================
-- 05_risk_guardrails.sql
-- Cross-sell must not push credit into distress. Loan status:
-- A finished OK, B finished unpaid, C running OK, D running in debt.
-- Bad-loan rate uses finished loans only (B / (A+B)); running loans have
-- not matured, mixing them in understates risk (maturity bias).
-- ============================================================================

-- 1a) Loan status distribution (scaffolded A/B/C/D) ---------------------------
WITH statuses(loan_status) AS (
    VALUES ('A'), ('B'), ('C'), ('D')
)
SELECT
    s.loan_status,
    COUNT(l.loan_id) AS loans,
    ROUND(COUNT(l.loan_id) * 1.0 / NULLIF(SUM(COUNT(l.loan_id)) OVER (), 0), 4) AS share
FROM statuses s
LEFT JOIN stg_loan l ON l.loan_status = s.loan_status
GROUP BY 1
ORDER BY 1;

-- 1b) Overall finished-loan bad rate B/(A+B) with explicit A/B/C/D counts ------
SELECT
    COUNT(*) AS total_loans,
    COUNT(*) FILTER (WHERE loan_status = 'A') AS finished_ok_a,
    COUNT(*) FILTER (WHERE loan_status = 'B') AS finished_unpaid_b,
    COUNT(*) FILTER (WHERE loan_status = 'C') AS running_ok_c,
    COUNT(*) FILTER (WHERE loan_status = 'D') AS running_in_debt_d,
    COUNT(*) FILTER (WHERE loan_status IN ('A', 'B')) AS finished_loans,
    ROUND(
        COUNT(*) FILTER (WHERE loan_status = 'B') * 1.0
        / NULLIF(COUNT(*) FILTER (WHERE loan_status IN ('A', 'B')), 0),
        4
    ) AS bad_rate_finished_loans,
    ROUND(
        COUNT(*) FILTER (WHERE loan_status IN ('B', 'D')) * 1.0
        / NULLIF(COUNT(*), 0),
        4
    ) AS trouble_bd_share_all_loans
FROM stg_loan;

-- 2) Bad rate by time from account opening to loan (scaffolded chronologically)
-- Hypothesis to check: very early loans (thin behavioural history) perform
-- worse than loans granted after the bank has observed the account.
WITH buckets(bucket_order, time_to_loan_bucket) AS (
    VALUES
        (1, '0_90d'),
        (2, '91_365d'),
        (3, '1_2y'),
        (4, 'over_2y')
),
loan_timing AS (
    SELECT
        l.*,
        DATE_DIFF('day', a.opened_date, l.loan_date) AS days_open_to_loan,
        CASE
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 90  THEN '0_90d'
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 365 THEN '91_365d'
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 730 THEN '1_2y'
            ELSE 'over_2y'
        END AS time_to_loan_bucket
    FROM stg_loan l
    JOIN dim_account a ON a.account_id = l.account_id
    WHERE NOT a.is_left_truncated
)
SELECT
    b.bucket_order,
    b.time_to_loan_bucket,
    COUNT(lt.loan_id) AS loans,
    COUNT(lt.loan_id) FILTER (WHERE lt.loan_status = 'A') AS finished_ok_a,
    COUNT(lt.loan_id) FILTER (WHERE lt.loan_status = 'B') AS finished_unpaid_b,
    COUNT(lt.loan_id) FILTER (WHERE lt.loan_status = 'C') AS running_ok_c,
    COUNT(lt.loan_id) FILTER (WHERE lt.loan_status = 'D') AS running_in_debt_d,
    COUNT(lt.loan_id) FILTER (WHERE lt.loan_status IN ('A', 'B')) AS finished_loans,
    ROUND(
        COUNT(lt.loan_id) FILTER (WHERE lt.loan_status = 'B') * 1.0
        / NULLIF(COUNT(lt.loan_id) FILTER (WHERE lt.loan_status IN ('A', 'B')), 0),
        4
    ) AS bad_rate_finished,
    ROUND(
        COUNT(lt.loan_id) FILTER (WHERE lt.loan_status IN ('B', 'D')) * 1.0
        / NULLIF(COUNT(lt.loan_id), 0),
        4
    ) AS trouble_bd_share_all_loans
FROM buckets b
LEFT JOIN loan_timing lt ON lt.time_to_loan_bucket = b.time_to_loan_bucket
GROUP BY 1, 2
ORDER BY 1;

-- 3a) Early 90d distress signals vs later loan outcome (landmark population) --
-- Uses the landmark90 table from 04: among accounts that adopted a loan in
-- days 91-455, did 0-90d negative balance / sanction interest precede a bad
-- finished loan? Scaffold preserves zero-count rows explicitly.
WITH groups_scaffold(group_order, group_90d) AS (
    VALUES
        (1, 'distress_signal_90d'),
        (2, 'no_distress_signal_90d')
),
adopted_loans AS (
    SELECT
        lm.account_id,
        l.loan_status,
        CASE
            WHEN lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1
                THEN 'distress_signal_90d'
            ELSE 'no_distress_signal_90d'
        END AS group_90d
    FROM landmark90 lm
    JOIN stg_loan l ON l.account_id = lm.account_id
    WHERE lm.adopted_loan = 1
)
SELECT
    g.group_order,
    g.group_90d,
    COUNT(al.account_id) AS adopted_loans,
    COUNT(al.account_id) FILTER (WHERE al.loan_status = 'A') AS finished_ok_a,
    COUNT(al.account_id) FILTER (WHERE al.loan_status = 'B') AS finished_unpaid_b,
    COUNT(al.account_id) FILTER (WHERE al.loan_status = 'C') AS running_ok_c,
    COUNT(al.account_id) FILTER (WHERE al.loan_status = 'D') AS running_in_debt_d,
    COUNT(al.account_id) FILTER (WHERE al.loan_status IN ('A', 'B')) AS finished_loans,
    ROUND(
        COUNT(al.account_id) FILTER (WHERE al.loan_status = 'B') * 1.0
        / NULLIF(COUNT(al.account_id) FILTER (WHERE al.loan_status IN ('A', 'B')), 0),
        4
    ) AS bad_rate_finished,
    ROUND(
        COUNT(al.account_id) FILTER (WHERE al.loan_status IN ('B', 'D')) * 1.0
        / NULLIF(COUNT(al.account_id), 0),
        4
    ) AS trouble_bd_share_all_loans
FROM groups_scaffold g
LEFT JOIN adopted_loans al ON al.group_90d = g.group_90d
GROUP BY 1, 2
ORDER BY 1;

-- 3b) Strictly pre-loan distress (trans_date < loan_date) across all loans ---
-- Evaluates the identical distress rule strictly before loan origination across
-- all non-left-truncated loans (682/682) to show why continuous offer-time
-- screening matters beyond a fixed day-90 checkpoint.
WITH pre_groups(group_order, pre_loan_group) AS (
    VALUES
        (1, 'pre_loan_distress_rule'),
        (2, 'no_pre_loan_distress_rule')
),
pre_loan_flags AS (
    SELECT
        l.loan_id,
        l.account_id,
        l.loan_status,
        COALESCE(
            AVG(CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0 END),
            0.0
        ) AS neg_share_pre,
        COALESCE(
            MAX(CASE WHEN t.service_group = 'sanction_interest' THEN 1 ELSE 0 END),
            0
        ) AS sanction_pre
    FROM stg_loan l
    JOIN dim_account a ON a.account_id = l.account_id
    LEFT JOIN fct_trans t
        ON t.account_id = l.account_id
       AND t.trans_date < l.loan_date
    WHERE NOT a.is_left_truncated
    GROUP BY 1, 2, 3
),
classified_pre AS (
    SELECT
        loan_id,
        loan_status,
        CASE
            WHEN neg_share_pre > 0.10 OR sanction_pre = 1
                THEN 'pre_loan_distress_rule'
            ELSE 'no_pre_loan_distress_rule'
        END AS pre_loan_group
    FROM pre_loan_flags
)
SELECT
    pg.group_order,
    pg.pre_loan_group,
    COUNT(cp.loan_id) AS loans,
    COUNT(cp.loan_id) FILTER (WHERE cp.loan_status = 'A') AS finished_ok_a,
    COUNT(cp.loan_id) FILTER (WHERE cp.loan_status = 'B') AS finished_unpaid_b,
    COUNT(cp.loan_id) FILTER (WHERE cp.loan_status = 'C') AS running_ok_c,
    COUNT(cp.loan_id) FILTER (WHERE cp.loan_status = 'D') AS running_in_debt_d,
    COUNT(cp.loan_id) FILTER (WHERE cp.loan_status IN ('A', 'B')) AS finished_loans,
    ROUND(
        COUNT(cp.loan_id) FILTER (WHERE cp.loan_status = 'B') * 1.0
        / NULLIF(COUNT(cp.loan_id) FILTER (WHERE cp.loan_status IN ('A', 'B')), 0),
        4
    ) AS bad_rate_finished,
    ROUND(
        COUNT(cp.loan_id) FILTER (WHERE cp.loan_status IN ('B', 'D')) * 1.0
        / NULLIF(COUNT(cp.loan_id), 0),
        4
    ) AS trouble_bd_share_all_loans
FROM pre_groups pg
LEFT JOIN classified_pre cp ON cp.pre_loan_group = pg.pre_loan_group
GROUP BY 1, 2
ORDER BY 1;

-- 4a) Distress prevalence in the landmark population (day-90 exclusion sizing)
SELECT
    COUNT(*) AS landmark_accounts,
    COUNT(*) FILTER (WHERE negative_balance_share_90d > 0.10) AS neg_balance_over_10pct,
    COUNT(*) FILTER (WHERE has_sanction_interest_90d = 1) AS sanction_interest_90d,
    COUNT(*) FILTER (
        WHERE negative_balance_share_90d > 0.10 OR has_sanction_interest_90d = 1
    ) AS excluded_from_credit_cross_sell,
    ROUND(
        AVG(
            CASE
                WHEN negative_balance_share_90d > 0.10 OR has_sanction_interest_90d = 1
                    THEN 1.0 ELSE 0
            END
        ),
        4
    ) AS excluded_share
FROM landmark90;

-- 4b) Multi-horizon exclusion sizing in landmark90 (0-90d to full window) -----
WITH horizons(horizon_order, horizon, max_day) AS (
    VALUES
        (1, '0_90d', 90),
        (2, '0_180d', 180),
        (3, '0_365d', 365),
        (4, 'full_observed_window', 999999)
),
acct_horizon AS (
    SELECT
        h.horizon_order,
        h.horizon,
        lm.account_id,
        COALESCE(
            AVG(CASE WHEN t.days_since_opening <= h.max_day THEN
                     CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0.0 END
                END),
            0.0
        ) AS neg_share_h,
        COALESCE(
            MAX(CASE WHEN t.days_since_opening <= h.max_day
                      AND t.service_group = 'sanction_interest'
                     THEN 1 ELSE 0 END),
            0
        ) AS has_sanction_h
    FROM horizons h
    CROSS JOIN landmark90 lm
    LEFT JOIN fct_trans t
        ON t.account_id = lm.account_id
       AND t.days_since_opening >= 0
    GROUP BY 1, 2, 3
)
SELECT
    horizon_order,
    horizon,
    COUNT(*) AS landmark_accounts,
    COUNT(*) FILTER (WHERE neg_share_h > 0.10) AS neg_balance_over_10pct,
    COUNT(*) FILTER (WHERE has_sanction_h = 1) AS sanction_interest_accounts,
    COUNT(*) FILTER (WHERE neg_share_h > 0.10 OR has_sanction_h = 1) AS excluded_accounts,
    ROUND(
        AVG(CASE WHEN neg_share_h > 0.10 OR has_sanction_h = 1 THEN 1.0 ELSE 0 END),
        4
    ) AS excluded_share
FROM acct_horizon
GROUP BY 1, 2
ORDER BY 1;

-- 5) Sanction interest over calendar time (portfolio health check) --------------
SELECT
    CAST(EXTRACT(YEAR FROM trans_date) AS INTEGER) AS calendar_year,
    COUNT(*) AS transactions,
    COUNT(*) FILTER (WHERE service_group = 'sanction_interest') AS sanction_interest_rows,
    COUNT(DISTINCT CASE WHEN service_group = 'sanction_interest' THEN account_id END)
        AS accounts_hit,
    COUNT(DISTINCT CASE WHEN balance_after < 0 THEN account_id END)
        AS accounts_with_neg_bal,
    ROUND(AVG(CASE WHEN balance_after < 0 THEN 1.0 ELSE 0 END), 4)
        AS negative_balance_share
FROM fct_trans
GROUP BY 1
ORDER BY 1;
