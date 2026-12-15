"""Phases 2-6 analysis, CSV exports, Wilson 95% CIs, sensitivity checks, and charts.

Rebuilds berka.duckdb cleanly from data/raw/ by default via sql/00_staging_duckdb.sql
and sql/01_data_quality_checks.sql (with DQ gate assertions) before executing
sql/02 through sql/05, exporting all Phase 2-4 CSVs, Phase 5 A/B sample-size
scenarios (outputs/p5_ab_sample_size.csv), Phase 6 star-schema Power BI tables
(outputs/pbi_*.csv), and generating charts 01-06 in report/charts/*.png. Pass
--reuse-db to skip rebuilding berka.duckdb when iterating on downstream queries.

Hard-coded assertions act as a regression gate for the published PKDD'99 Berka
dataset counts and key denominators. Does NOT use statsmodels or fit logistic
regression (intentionally skipped per Gate 2 user decision).
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import sys
import duckdb
import matplotlib.pyplot as plt
import matplotlib.ticker as mtick
import numpy as np
import pandas as pd
from scipy import stats


REPO_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = REPO_ROOT / "berka.duckdb"
SQL_DIR = REPO_ROOT / "sql"
OUT_DIR = REPO_ROOT / "outputs"
CHART_DIR = REPO_ROOT / "report" / "charts"

# Cohesive minimal palette
NAVY = "#2B4C7E"
TEAL = "#3B8EA5"
AMBER = "#D17A47"
SLATE = "#6B7280"
LIGHT_GREY = "#D1D5DB"
GRID_GREY = "#CBD5E1"
DARK_TEXT = "#111827"
SUB_TEXT = "#4B5563"


def wilson_ci(k: int | float, n: int | float, alpha: float = 0.05) -> tuple[float, float]:
    """Return Wilson score (low, high) interval using scipy.stats.binomtest."""
    n_int = int(n)
    k_int = int(k)
    if n_int <= 0:
        return (np.nan, np.nan)
    res = stats.binomtest(k_int, n_int).proportion_ci(
        confidence_level=1.0 - alpha, method="wilson"
    )
    return (round(float(res.low), 4), round(float(res.high), 4))


def add_wilson_columns(
    df: pd.DataFrame,
    count_col: str,
    n_col: str,
    prefix: str,
) -> pd.DataFrame:
    """Append <prefix>_low and <prefix>_high Wilson 95% CI columns."""
    lows: list[float] = []
    highs: list[float] = []
    for k_val, n_val in zip(df[count_col], df[n_col]):
        lo, hi = wilson_ci(k_val, n_val)
        lows.append(lo)
        highs.append(hi)
    out = df.copy()
    out[f"{prefix}_low"] = lows
    out[f"{prefix}_high"] = highs
    return out


def run_sql_file_statements(
    con: duckdb.DuckDBPyConnection,
    sql_path: Path,
) -> list[pd.DataFrame]:
    """Execute all statements in a SQL file via con.extract_statements()."""
    sql_text = sql_path.read_text(encoding="utf-8")
    stmts = con.extract_statements(sql_text)
    select_dfs: list[pd.DataFrame] = []
    for stmt in stmts:
        res = con.execute(stmt)
        if stmt.type == duckdb.StatementType.SELECT:
            select_dfs.append(res.fetchdf())
    return select_dfs


FLOAT_PROTECTED_SUBSTRINGS = (
    "rate",
    "share",
    "avg_",
    "ci_",
    "lift",
    "amount",
    "balance",
    "salary",
    "payment",
    "arrivals",
    "months",
    "alpha",
    "power",
    "mde_",
    "p25_",
    "median_",
    "p75_",
    "headline_",
    "sens_",
)


def normalize_integer_count_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Cast DuckDB HUGEINT/sum floats representing whole-number counts to integer dtypes."""
    out = df.copy()
    for col in out.columns:
        if pd.api.types.is_float_dtype(out[col]):
            if any(tok in col for tok in FLOAT_PROTECTED_SUBSTRINGS):
                continue
            non_null = out[col].dropna()
            if len(non_null) > 0 and ((non_null % 1) == 0).all():
                if out[col].isna().any():
                    out[col] = out[col].round().astype("Int64")
                else:
                    out[col] = out[col].round().astype("int64")
    return out


def save_csv(df: pd.DataFrame, filename: str) -> pd.DataFrame:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / filename
    cleaned = normalize_integer_count_columns(df)
    cleaned.to_csv(out_path, index=False, encoding="utf-8")
    return cleaned


def export_phase2(con: duckdb.DuckDBPyConnection) -> dict[str, pd.DataFrame]:
    """Execute SQL 02 and 03 and export all Phase 2 CSVs."""
    tables: dict[str, pd.DataFrame] = {}

    # SQL 02: 6 SELECT statements
    res_02 = run_sql_file_statements(con, SQL_DIR / "02_cohort_retention.sql")
    assert len(res_02) == 6, f"Expected 6 SELECTs in 02, got {len(res_02)}"
    names_02 = [
        "02_cohort_active_rate_matrix.csv",
        "02_pooled_active_rate.csv",
        "02_calendar_activity.csv",
        "02_dormancy_by_breadth.csv",
        "02_sensitivity_pooled_active_rate.csv",
        "02_sensitivity_dormancy_180d.csv",
    ]
    for name, df in zip(names_02, res_02):
        save_csv(df, name)
        tables[name] = df

    # SQL 03: 1 CREATE TABLE + 7 SELECT statements
    res_03 = run_sql_file_statements(con, SQL_DIR / "03_funnel_service_breadth.sql")
    assert len(res_03) == 7, f"Expected 7 SELECTs in 03, got {len(res_03)}"

    # Explicit funnel denominator reconciliation (4,500 -> funnel_base)
    funnel_recon_sql = """
    WITH stages(reconciliation_stage) AS (
        VALUES
            ('1_left_truncated'),
            ('2_right_censored_365d'),
            ('3_funnel_eligible')
    ),
    classified AS (
        SELECT
            a.account_id,
            CASE
                WHEN a.is_left_truncated THEN '1_left_truncated'
                WHEN a.opened_date + INTERVAL 365 DAY > b.data_end THEN '2_right_censored_365d'
                ELSE '3_funnel_eligible'
            END AS reconciliation_stage
        FROM dim_account a, dataset_bounds b
    )
    SELECT
        s.reconciliation_stage,
        COUNT(c.account_id) AS accounts,
        ROUND(COUNT(c.account_id) * 1.0 / NULLIF(SUM(COUNT(c.account_id)) OVER (), 0), 4)
            AS share_of_total,
        SUM(COUNT(c.account_id)) OVER () AS total_accounts_check
    FROM stages s
    LEFT JOIN classified c ON c.reconciliation_stage = s.reconciliation_stage
    GROUP BY 1
    ORDER BY 1;
    """
    df_funnel_recon = con.execute(funnel_recon_sql).fetchdf()
    assert int(df_funnel_recon["accounts"].sum()) == 4500
    assert int(
        df_funnel_recon.loc[
            df_funnel_recon["reconciliation_stage"] == "3_funnel_eligible", "accounts"
        ].iloc[0]
    ) == int(res_03[0]["eligible_accounts"].iloc[0])
    save_csv(df_funnel_recon, "03_funnel_denominator_reconciliation.csv")
    tables["03_funnel_denominator_reconciliation.csv"] = df_funnel_recon

    names_03 = [
        "03_activation_funnel.csv",
        "03_time_to_first_event.csv",
        "03_breadth_vs_engagement.csv",
        "03_funnel_by_age_band.csv",
        "03_funnel_by_statement_frequency.csv",
        "03_first_service_summary.csv",
        "03_service_transition_matrix.csv",
    ]
    for name, df in zip(names_03, res_03):
        tables[name] = save_csv(df, name)

    return tables


def export_sipo_onboarding_timing(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Export SIPO (bill_payment) onboarding timing across dim_account, funnel_base, and landmark90 segments."""
    sipo_sql = """
    WITH first_sipo AS (
        SELECT
            account_id,
            MIN(days_since_opening) AS first_sipo_day
        FROM fct_trans
        WHERE service_group = 'bill_payment'
          AND days_since_opening >= 0
        GROUP BY 1
    ),
    sipo_orders AS (
        SELECT DISTINCT account_id
        FROM stg_order
        WHERE order_purpose = 'bill_payment'
    ),
    seg AS (
        SELECT
            lm.account_id,
            CASE
                WHEN lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1
                    THEN 'landmark90_D_distressed_exclude_from_credit'
                WHEN lm.breadth_90d >= 3 AND lm.credit_months_90d >= 3
                    THEN 'landmark90_A_broad_and_regular_inflow'
                WHEN lm.has_bill_payment_90d = 1 OR lm.has_insurance_90d = 1
                    THEN 'landmark90_B_recurring_bill_payer'
                WHEN lm.breadth_90d <= 1
                    THEN 'landmark90_C_single_service'
                ELSE 'landmark90_E_other'
            END AS seg_name
        FROM landmark90 lm
    ),
    populations AS (
        SELECT 1 AS group_order, 'all_accounts' AS population_group, account_id FROM dim_account
        UNION ALL
        SELECT 2, 'funnel_eligible_365d', account_id FROM funnel_base
        UNION ALL
        SELECT
            CASE seg_name
                WHEN 'landmark90_A_broad_and_regular_inflow' THEN 3
                WHEN 'landmark90_B_recurring_bill_payer' THEN 4
                WHEN 'landmark90_C_single_service' THEN 5
                WHEN 'landmark90_D_distressed_exclude_from_credit' THEN 6
                ELSE 7
            END,
            seg_name,
            account_id
        FROM seg
    )
    SELECT
        p.group_order,
        p.population_group,
        COUNT(*) AS accounts,
        SUM(CASE WHEN s.first_sipo_day BETWEEN 0 AND 90 THEN 1 ELSE 0 END) AS sipo_0_90d_accounts,
        ROUND(AVG(CASE WHEN s.first_sipo_day BETWEEN 0 AND 90 THEN 1.0 ELSE 0.0 END), 4)
            AS sipo_0_90d_rate,
        SUM(CASE WHEN s.first_sipo_day BETWEEN 91 AND 365 THEN 1 ELSE 0 END)
            AS sipo_91_365d_new_accounts,
        ROUND(AVG(CASE WHEN s.first_sipo_day BETWEEN 91 AND 365 THEN 1.0 ELSE 0.0 END), 4)
            AS sipo_91_365d_new_rate,
        SUM(CASE WHEN s.first_sipo_day IS NOT NULL THEN 1 ELSE 0 END) AS sipo_ever_trans_accounts,
        ROUND(AVG(CASE WHEN s.first_sipo_day IS NOT NULL THEN 1.0 ELSE 0.0 END), 4)
            AS sipo_ever_trans_rate,
        QUANTILE_CONT(s.first_sipo_day, 0.25) AS p25_first_sipo_day,
        QUANTILE_CONT(s.first_sipo_day, 0.50) AS median_first_sipo_day,
        QUANTILE_CONT(s.first_sipo_day, 0.75) AS p75_first_sipo_day,
        COUNT(o.account_id) AS cross_sectional_sipo_order_accounts,
        ROUND(COUNT(o.account_id) * 1.0 / COUNT(*), 4) AS cross_sectional_sipo_order_rate
    FROM populations p
    LEFT JOIN first_sipo s ON s.account_id = p.account_id
    LEFT JOIN sipo_orders o ON o.account_id = p.account_id
    GROUP BY 1, 2
    ORDER BY 1;
    """
    df_sipo = con.execute(sipo_sql).fetchdf()
    # PKDD'99 regression gate assertions for SIPO timing
    sipo_idx = df_sipo.set_index("population_group")
    assert int(sipo_idx.loc["all_accounts", "sipo_ever_trans_accounts"]) == 3297
    assert int(sipo_idx.loc["all_accounts", "cross_sectional_sipo_order_accounts"]) == 3365
    assert float(sipo_idx.loc["all_accounts", "median_first_sipo_day"]) == 150.0
    assert int(sipo_idx.loc["landmark90_E_other", "sipo_91_365d_new_accounts"]) == 2575
    assert int(sipo_idx.loc["landmark90_E_other", "sipo_ever_trans_accounts"]) == 2584
    assert float(sipo_idx.loc["landmark90_E_other", "median_first_sipo_day"]) == 151.0
    return save_csv(df_sipo, "03_sipo_onboarding_timing.csv")


def export_phase3(con: duckdb.DuckDBPyConnection) -> dict[str, pd.DataFrame]:
    """Execute SQL 04 and export all Phase 3 CSVs with Wilson 95% CIs & sensitivity."""
    tables: dict[str, pd.DataFrame] = {}

    # SQL 04: 1 CREATE TABLE + 6 SELECT statements
    res_04 = run_sql_file_statements(con, SQL_DIR / "04_landmark90_next_best_service.sql")
    assert len(res_04) == 6, f"Expected 6 SELECTs in 04, got {len(res_04)}"

    # 1) Base rates with Wilson 95% CIs
    df_base = res_04[0].copy()
    df_base = add_wilson_columns(df_base, "adopted_any", "landmark_accounts", "ci_any")
    df_base = add_wilson_columns(df_base, "adopted_loan", "landmark_accounts", "ci_loan")
    df_base = add_wilson_columns(df_base, "adopted_card", "landmark_accounts", "ci_card")
    save_csv(df_base, "04_landmark90_base_rates.csv")
    tables["04_landmark90_base_rates.csv"] = df_base

    # 2) Breadth buckets with exact loan/card counts & Wilson 95% CIs + small_cell_flag
    df_breadth = con.execute(
        """
        SELECT
            CASE WHEN breadth_90d >= 3 THEN '3_plus'
                 ELSE CAST(breadth_90d AS VARCHAR) END AS breadth_90d_bucket,
            COUNT(*) AS accounts,
            SUM(adopted_any_product) AS adopted_any,
            ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
            SUM(adopted_loan) AS adopted_loan,
            ROUND(AVG(adopted_loan * 1.0), 4) AS adoption_rate_loan,
            SUM(adopted_card) AS adopted_card,
            ROUND(AVG(adopted_card * 1.0), 4) AS adoption_rate_card,
            ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
        FROM landmark90
        GROUP BY 1
        ORDER BY 1;
        """
    ).fetchdf()
    df_breadth = add_wilson_columns(df_breadth, "adopted_any", "accounts", "ci_any")
    df_breadth = add_wilson_columns(df_breadth, "adopted_loan", "accounts", "ci_loan")
    df_breadth = add_wilson_columns(df_breadth, "adopted_card", "accounts", "ci_card")
    df_breadth["small_cell_flag"] = df_breadth["accounts"] < 30
    save_csv(df_breadth, "04_landmark90_by_breadth.csv")
    tables["04_landmark90_by_breadth.csv"] = df_breadth

    # 3) Segments with loan/card/overlap/90d/dormancy + Wilson 95% CIs + small_cell_flag
    seg_detail_sql = """
    WITH last_cust AS (
        SELECT account_id, MAX(trans_date) AS last_cust_date
        FROM fct_trans
        WHERE is_customer_initiated
        GROUP BY 1
    ),
    segmented AS (
        SELECT
            lm.*,
            CASE
                WHEN lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1
                    THEN 'D_distressed_exclude_from_credit'
                WHEN lm.breadth_90d >= 3 AND lm.credit_months_90d >= 3
                    THEN 'A_broad_and_regular_inflow'
                WHEN lm.has_bill_payment_90d = 1 OR lm.has_insurance_90d = 1
                    THEN 'B_recurring_bill_payer'
                WHEN lm.breadth_90d <= 1
                    THEN 'C_single_service'
                ELSE 'E_other'
            END AS segment,
            COALESCE((
                SELECT MAX(CASE WHEN p.product = 'loan'
                                 AND DATE_DIFF('day', lm.opened_date, p.event_date) BETWEEN 91 AND 180
                                THEN 1 ELSE 0 END)
                FROM product_events p
                WHERE p.account_id = lm.account_id
            ), 0) AS adopted_loan_90d_post,
            COALESCE((
                SELECT MAX(CASE WHEN p.product = 'card'
                                 AND DATE_DIFF('day', lm.opened_date, p.event_date) BETWEEN 91 AND 180
                                THEN 1 ELSE 0 END)
                FROM product_events p
                WHERE p.account_id = lm.account_id
            ), 0) AS adopted_card_90d_post,
            CASE
                WHEN lc.last_cust_date IS NULL
                  OR DATE_DIFF('day', lc.last_cust_date, b.data_end) >= 180
                    THEN 1 ELSE 0
            END AS is_dormant_180d
        FROM landmark90 lm
        CROSS JOIN dataset_bounds b
        LEFT JOIN last_cust lc ON lc.account_id = lm.account_id
    )
    SELECT
        segment,
        COUNT(*) AS accounts,
        ROUND(COUNT(*) * 1.0 / SUM(COUNT(*)) OVER (), 4) AS share_of_landmark,
        SUM(adopted_any_product) AS adopted_any,
        ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
        ROUND(AVG(adopted_any_product * 1.0)
              / NULLIF((SELECT AVG(adopted_any_product * 1.0) FROM landmark90), 0), 2)
            AS lift_vs_base,
        ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12,
        SUM(adopted_loan) AS adopted_loan,
        ROUND(AVG(adopted_loan * 1.0), 4) AS adoption_rate_loan,
        SUM(adopted_card) AS adopted_card,
        ROUND(AVG(adopted_card * 1.0), 4) AS adoption_rate_card,
        SUM(CASE WHEN adopted_loan = 1 AND adopted_card = 1 THEN 1 ELSE 0 END) AS adopted_both,
        SUM(CASE WHEN adopted_loan = 1 AND adopted_card = 0 THEN 1 ELSE 0 END) AS adopted_loan_only,
        SUM(CASE WHEN adopted_loan = 0 AND adopted_card = 1 THEN 1 ELSE 0 END) AS adopted_card_only,
        SUM(adopted_loan_90d_post) AS adopted_loan_90d_post,
        SUM(adopted_card_90d_post) AS adopted_card_90d_post,
        SUM(is_dormant_180d) AS dormant_180d_accounts,
        ROUND(AVG(is_dormant_180d * 1.0), 4) AS dormant_180d_rate
    FROM segmented
    GROUP BY 1
    ORDER BY 1;
    """
    df_seg = con.execute(seg_detail_sql).fetchdf()
    # Keep ci_any_low/ci_any_high directly after avg_active_months_4_12 as before, then extras
    df_seg = add_wilson_columns(df_seg, "adopted_any", "accounts", "ci_any")
    df_seg["small_cell_flag"] = df_seg["accounts"] < 30
    seg_idx = df_seg.set_index("segment")
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "accounts"]) == 651
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_loan"]) == 154
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_card"]) == 57
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_both"]) == 16
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_loan_only"]) == 138
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_card_only"]) == 41
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_loan_90d_post"]) == 32
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "adopted_card_90d_post"]) == 0
    assert int(seg_idx.loc["A_broad_and_regular_inflow", "dormant_180d_accounts"]) == 0
    tables["04_landmark90_by_segment.csv"] = save_csv(df_seg, "04_landmark90_by_segment.csv")

    # 4) Priority score with Wilson 95% CIs + small_cell_flag
    df_score = res_04[3].copy()
    df_score = add_wilson_columns(df_score, "adopted_any", "accounts", "ci_any")
    df_score["small_cell_flag"] = df_score["accounts"] < 30
    save_csv(df_score, "04_landmark90_by_priority_score.csv")
    tables["04_landmark90_by_priority_score.csv"] = df_score

    # 5) Cohort year with adopted_any + Wilson 95% CIs + small_cell_flag
    df_cohort = con.execute(
        """
        SELECT
            cohort_year,
            COUNT(*) AS accounts,
            SUM(adopted_any_product) AS adopted_any,
            ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
            ROUND(AVG(CASE WHEN breadth_90d >= 3 THEN 1.0 ELSE 0 END), 4)
                AS breadth_3plus_share,
            ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
        FROM landmark90
        GROUP BY 1
        ORDER BY 1;
        """
    ).fetchdf()
    df_cohort = add_wilson_columns(df_cohort, "adopted_any", "accounts", "ci_any")
    df_cohort["small_cell_flag"] = df_cohort["accounts"] < 30
    save_csv(df_cohort, "04_landmark90_by_cohort_year.csv")
    tables["04_landmark90_by_cohort_year.csv"] = df_cohort

    # 6) Waterfall (4 rows summing to 4,500)
    df_waterfall = res_04[5].copy()
    assert len(df_waterfall) == 4
    assert int(df_waterfall["accounts"].sum()) == 4500
    assert int(df_waterfall["total_accounts_check"].iloc[0]) == 4500
    assert int(
        df_waterfall.loc[
            df_waterfall["waterfall_stage"] == "4_landmark_eligible", "accounts"
        ].iloc[0]
    ) == int(df_base["landmark_accounts"].iloc[0])
    save_csv(df_waterfall, "04_landmark90_waterfall.csv")
    tables["04_landmark90_waterfall.csv"] = df_waterfall

    # 7) Early adopters (<= 90d) explicit breakdown
    early_sql = """
    WITH acct_early AS (
        SELECT
            a.account_id,
            a.is_left_truncated,
            (a.opened_date + INTERVAL 455 DAY <= b.data_end) AS obs_455d,
            MAX(CASE WHEN p.product = 'loan'
                      AND DATE_DIFF('day', a.opened_date, p.event_date) <= 90
                     THEN 1 ELSE 0 END) AS early_loan,
            MAX(CASE WHEN p.product = 'card'
                      AND DATE_DIFF('day', a.opened_date, p.event_date) <= 90
                     THEN 1 ELSE 0 END) AS early_card,
            MAX(CASE WHEN p.product IS NOT NULL
                      AND DATE_DIFF('day', a.opened_date, p.event_date) <= 90
                     THEN 1 ELSE 0 END) AS early_any
        FROM dim_account a
        CROSS JOIN dataset_bounds b
        LEFT JOIN product_events p ON p.account_id = a.account_id
        GROUP BY 1, 2, 3
    ),
    min_days AS (
        SELECT
            MIN(CASE WHEN p.product = 'loan'
                     THEN DATE_DIFF('day', a.opened_date, p.event_date) END) AS min_loan_days,
            MIN(CASE WHEN p.product = 'card'
                     THEN DATE_DIFF('day', a.opened_date, p.event_date) END) AS min_card_days
        FROM product_events p
        JOIN dim_account a ON a.account_id = p.account_id
    )
    SELECT
        'early_loan_le_90d' AS metric,
        'loan' AS product,
        'non_left_truncated_and_455d_obs' AS scope,
        SUM(CASE WHEN NOT is_left_truncated AND obs_455d AND early_loan = 1 THEN 1 ELSE 0 END) AS accounts,
        ROUND(SUM(CASE WHEN NOT is_left_truncated AND obs_455d AND early_loan = 1 THEN 1.0 ELSE 0 END) / 4500.0, 4) AS share_of_total_4500,
        (SELECT min_loan_days FROM min_days) AS min_days_since_opening_observed
    FROM acct_early
    UNION ALL
    SELECT
        'early_card_le_90d',
        'card',
        'non_left_truncated_and_455d_obs',
        SUM(CASE WHEN NOT is_left_truncated AND obs_455d AND early_card = 1 THEN 1 ELSE 0 END),
        ROUND(SUM(CASE WHEN NOT is_left_truncated AND obs_455d AND early_card = 1 THEN 1.0 ELSE 0 END) / 4500.0, 4),
        (SELECT min_card_days FROM min_days)
    FROM acct_early
    UNION ALL
    SELECT
        'early_any_le_90d_waterfall_stage3',
        'any',
        'non_left_truncated_and_455d_obs',
        SUM(CASE WHEN NOT is_left_truncated AND obs_455d AND early_any = 1 THEN 1 ELSE 0 END),
        ROUND(SUM(CASE WHEN NOT is_left_truncated AND obs_455d AND early_any = 1 THEN 1.0 ELSE 0 END) / 4500.0, 4),
        LEAST((SELECT min_loan_days FROM min_days), (SELECT min_card_days FROM min_days))
    FROM acct_early
    UNION ALL
    SELECT
        'early_any_le_90d_all_accounts',
        'any',
        'all_4500_incl_truncated_and_censored',
        SUM(early_any),
        ROUND(SUM(early_any * 1.0) / 4500.0, 4),
        LEAST((SELECT min_loan_days FROM min_days), (SELECT min_card_days FROM min_days))
    FROM acct_early;
    """
    df_early = con.execute(early_sql).fetchdf()
    save_csv(df_early, "04_early_adopters_summary.csv")
    tables["04_early_adopters_summary.csv"] = df_early

    # 8) Stratified breadth x owner_age_band (12 cells)
    strat_age_sql = """
    SELECT
        owner_age_band,
        CASE WHEN breadth_90d >= 3 THEN '3_plus'
             ELSE CAST(breadth_90d AS VARCHAR) END AS breadth_90d_bucket,
        COUNT(*) AS accounts,
        SUM(adopted_any_product) AS adopted_any,
        ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
        SUM(adopted_loan) AS adopted_loan,
        ROUND(AVG(adopted_loan * 1.0), 4) AS adoption_rate_loan,
        SUM(adopted_card) AS adopted_card,
        ROUND(AVG(adopted_card * 1.0), 4) AS adoption_rate_card,
        ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
    FROM landmark90
    GROUP BY 1, 2
    ORDER BY
        CASE owner_age_band
            WHEN 'under_25' THEN 1
            WHEN '25_34' THEN 2
            WHEN '35_49' THEN 3
            WHEN '50_plus' THEN 4
            ELSE 5
        END,
        1, 2;
    """
    df_strat_age = con.execute(strat_age_sql).fetchdf()
    df_strat_age = add_wilson_columns(df_strat_age, "adopted_any", "accounts", "ci_any")
    df_strat_age["small_cell_flag"] = df_strat_age["accounts"] < 30
    save_csv(df_strat_age, "04_stratified_breadth_age_band.csv")
    tables["04_stratified_breadth_age_band.csv"] = df_strat_age

    # 9) Stratified breadth x cohort_year (15 cells)
    strat_cohort_sql = """
    SELECT
        cohort_year,
        CASE WHEN breadth_90d >= 3 THEN '3_plus'
             ELSE CAST(breadth_90d AS VARCHAR) END AS breadth_90d_bucket,
        COUNT(*) AS accounts,
        SUM(adopted_any_product) AS adopted_any,
        ROUND(AVG(adopted_any_product * 1.0), 4) AS adoption_rate_any,
        SUM(adopted_loan) AS adopted_loan,
        ROUND(AVG(adopted_loan * 1.0), 4) AS adoption_rate_loan,
        SUM(adopted_card) AS adopted_card,
        ROUND(AVG(adopted_card * 1.0), 4) AS adoption_rate_card,
        ROUND(AVG(active_months_4_12_approx), 2) AS avg_active_months_4_12
    FROM landmark90
    GROUP BY 1, 2
    ORDER BY 1, 2;
    """
    df_strat_cohort = con.execute(strat_cohort_sql).fetchdf()
    df_strat_cohort = add_wilson_columns(df_strat_cohort, "adopted_any", "accounts", "ci_any")
    df_strat_cohort["small_cell_flag"] = df_strat_cohort["accounts"] < 30
    save_csv(df_strat_cohort, "04_stratified_breadth_cohort_year.csv")
    tables["04_stratified_breadth_cohort_year.csv"] = df_strat_cohort

    # 10) 30 / 60 / 90-day landmark sensitivity (fixed 455d AND rolling 365d)
    sens_frames: list[pd.DataFrame] = []
    for horizon_mode in ["fixed_455d", "rolling_365d"]:
        for L in [30, 60, 90]:
            obs_days = 455 if horizon_mode == "fixed_455d" else L + 365
            outcome_end = 455 if horizon_mode == "fixed_455d" else L + 365
            eng_end = L + 275  # 275-day engagement window (91..365 at L=90)
            outcome_label = f"days_{L+1}_{outcome_end}"

            sens_sql = f"""
            WITH eligible AS (
                SELECT a.*
                FROM dim_account a, dataset_bounds b
                WHERE NOT a.is_left_truncated
                  AND a.opened_date + INTERVAL {obs_days} DAY <= b.data_end
                  AND NOT EXISTS (
                      SELECT 1 FROM product_events p
                      WHERE p.account_id = a.account_id
                        AND DATE_DIFF('day', a.opened_date, p.event_date) <= {L}
                  )
            ),
            features AS (
                SELECT
                    account_id,
                    COUNT(DISTINCT CASE WHEN counts_toward_breadth THEN service_group END)
                        AS breadth_Ld,
                    MAX(CASE WHEN service_group = 'bill_payment' THEN 1 ELSE 0 END)
                        AS has_bill_payment_Ld,
                    MAX(CASE WHEN service_group = 'insurance_payment' THEN 1 ELSE 0 END)
                        AS has_insurance_Ld,
                    COUNT(DISTINCT CASE WHEN trans_type = 'credit' AND is_customer_initiated
                                        THEN DATE_TRUNC('month', trans_date) END)
                        AS credit_months_Ld,
                    AVG(CASE WHEN balance_after < 0 THEN 1.0 ELSE 0 END)
                        AS negative_balance_share_Ld,
                    MAX(CASE WHEN service_group = 'sanction_interest' THEN 1 ELSE 0 END)
                        AS has_sanction_interest_Ld
                FROM fct_trans
                WHERE days_since_opening BETWEEN 0 AND {L}
                GROUP BY 1
            ),
            outcomes AS (
                SELECT
                    e.account_id,
                    MAX(CASE WHEN p.product IS NOT NULL THEN 1 ELSE 0 END)
                        AS adopted_any_product
                FROM eligible e
                LEFT JOIN product_events p
                    ON p.account_id = e.account_id
                   AND DATE_DIFF('day', e.opened_date, p.event_date) BETWEEN {L + 1} AND {outcome_end}
                GROUP BY 1
            ),
            engagement AS (
                SELECT
                    account_id,
                    COUNT(DISTINCT DATE_TRUNC('month', trans_date)) AS active_months_post
                FROM fct_trans
                WHERE days_since_opening BETWEEN {L + 1} AND {eng_end}
                  AND is_customer_initiated
                GROUP BY 1
            ),
            lm AS (
                SELECT
                    e.account_id,
                    COALESCE(f.breadth_Ld, 0) AS breadth_Ld,
                    CASE WHEN COALESCE(f.breadth_Ld, 0) >= 3 THEN '3_plus'
                         ELSE CAST(COALESCE(f.breadth_Ld, 0) AS VARCHAR) END AS breadth_bucket,
                    CASE
                        WHEN COALESCE(f.negative_balance_share_Ld, 0) > 0.10
                          OR COALESCE(f.has_sanction_interest_Ld, 0) = 1
                            THEN 'D_distressed_exclude_from_credit'
                        WHEN COALESCE(f.breadth_Ld, 0) >= 3
                         AND COALESCE(f.credit_months_Ld, 0) >= 3
                            THEN 'A_broad_and_regular_inflow'
                        WHEN COALESCE(f.has_bill_payment_Ld, 0) = 1
                          OR COALESCE(f.has_insurance_Ld, 0) = 1
                            THEN 'B_recurring_bill_payer'
                        WHEN COALESCE(f.breadth_Ld, 0) <= 1
                            THEN 'C_single_service'
                        ELSE 'E_other'
                    END AS segment,
                    o.adopted_any_product,
                    COALESCE(g.active_months_post, 0) AS active_months_post
                FROM eligible e
                LEFT JOIN features f   ON f.account_id = e.account_id
                LEFT JOIN outcomes o   ON o.account_id = e.account_id
                LEFT JOIN engagement g ON g.account_id = e.account_id
            ),
            base_stats AS (
                SELECT
                    COUNT(*) AS eligible_accounts,
                    AVG(adopted_any_product * 1.0) AS base_rate_any
                FROM lm
            ),
            breadth_scaffold(group_value) AS (
                VALUES ('0'), ('1'), ('2'), ('3_plus')
            ),
            segment_scaffold(group_value) AS (
                VALUES
                    ('A_broad_and_regular_inflow'),
                    ('B_recurring_bill_payer'),
                    ('C_single_service'),
                    ('D_distressed_exclude_from_credit'),
                    ('E_other')
            ),
            breadth_agg AS (
                SELECT
                    'breadth_bucket' AS grouping_type,
                    s.group_value,
                    MAX(b.eligible_accounts) AS eligible_accounts,
                    COUNT(lm.account_id) AS group_accounts,
                    ROUND(COUNT(lm.account_id) * 1.0 / MAX(b.eligible_accounts), 4) AS share_of_eligible,
                    COALESCE(SUM(lm.adopted_any_product), 0) AS adopted_any,
                    ROUND(COALESCE(AVG(lm.adopted_any_product * 1.0), 0.0), 4) AS adoption_rate_any,
                    ROUND(MAX(b.base_rate_any), 4) AS base_rate_any,
                    ROUND(CASE WHEN COUNT(lm.account_id) > 0
                               THEN AVG(lm.adopted_any_product * 1.0) / NULLIF(MAX(b.base_rate_any), 0)
                               ELSE NULL END, 2) AS lift_vs_base,
                    ROUND(AVG(lm.active_months_post), 2) AS avg_active_months_post
                FROM breadth_scaffold s
                CROSS JOIN base_stats b
                LEFT JOIN lm ON lm.breadth_bucket = s.group_value
                GROUP BY 1, 2
            ),
            segment_agg AS (
                SELECT
                    'segment' AS grouping_type,
                    s.group_value,
                    MAX(b.eligible_accounts) AS eligible_accounts,
                    COUNT(lm.account_id) AS group_accounts,
                    ROUND(COUNT(lm.account_id) * 1.0 / MAX(b.eligible_accounts), 4) AS share_of_eligible,
                    COALESCE(SUM(lm.adopted_any_product), 0) AS adopted_any,
                    ROUND(COALESCE(AVG(lm.adopted_any_product * 1.0), 0.0), 4) AS adoption_rate_any,
                    ROUND(MAX(b.base_rate_any), 4) AS base_rate_any,
                    ROUND(CASE WHEN COUNT(lm.account_id) > 0
                               THEN AVG(lm.adopted_any_product * 1.0) / NULLIF(MAX(b.base_rate_any), 0)
                               ELSE NULL END, 2) AS lift_vs_base,
                    ROUND(AVG(lm.active_months_post), 2) AS avg_active_months_post
                FROM segment_scaffold s
                CROSS JOIN base_stats b
                LEFT JOIN lm ON lm.segment = s.group_value
                GROUP BY 1, 2
            )
            SELECT * FROM breadth_agg
            UNION ALL
            SELECT * FROM segment_agg
            ORDER BY grouping_type, group_value;
            """
            df_l = con.execute(sens_sql).fetchdf()
            # Drop breadth_bucket '0' if 0 rows everywhere (keep segments always)
            df_l = df_l[
                ~(
                    (df_l["grouping_type"] == "breadth_bucket")
                    & (df_l["group_value"] == "0")
                    & (df_l["group_accounts"] == 0)
                )
            ].copy()
            df_l.insert(0, "outcome_window", outcome_label)
            df_l.insert(0, "landmark_days", L)
            df_l.insert(0, "horizon_mode", horizon_mode)
            df_l = add_wilson_columns(df_l, "adopted_any", "group_accounts", "ci_any")

            # Rank non-empty groups within each grouping_type by adoption_rate_any descending
            ranks = []
            for idx, row in df_l.iterrows():
                if row["group_accounts"] == 0:
                    ranks.append(pd.NA)
                else:
                    sub = df_l[
                        (df_l["grouping_type"] == row["grouping_type"])
                        & (df_l["group_accounts"] > 0)
                    ]
                    rank_val = int(
                        (sub["adoption_rate_any"] > row["adoption_rate_any"]).sum() + 1
                    )
                    ranks.append(rank_val)
            df_l["rank_within_grouping"] = pd.Series(ranks, dtype="Int64", index=df_l.index)
            df_l["small_cell_flag"] = df_l["group_accounts"] < 30

            notes = []
            for _, row in df_l.iterrows():
                if L == 30 and row["group_value"] == "A_broad_and_regular_inflow":
                    notes.append(
                        "Structurally n=0 at L=30: days 0-30 spans at most 2 calendar months so credit_months>=3 is impossible"
                    )
                elif row["group_accounts"] == 0:
                    notes.append("Zero accounts in window")
                elif row["group_accounts"] < 30:
                    notes.append("Small cell (n < 30); wide Wilson CI")
                else:
                    notes.append("")
            df_l["structural_note"] = notes
            sens_frames.append(df_l)

    df_sens = pd.concat(sens_frames, ignore_index=True)
    save_csv(df_sens, "04_landmark_sensitivity_30_60_90.csv")
    tables["04_landmark_sensitivity_30_60_90.csv"] = df_sens

    return tables


def configure_style() -> None:
    plt.rcParams.update(
        {
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "axes.edgecolor": LIGHT_GREY,
            "axes.linewidth": 0.8,
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial"],
            "font.size": 9.5,
            "axes.titlesize": 11,
            "axes.labelsize": 9.5,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "xtick.color": SUB_TEXT,
            "ytick.color": DARK_TEXT,
            "text.color": DARK_TEXT,
        }
    )


def style_axes(ax: plt.Axes, grid_axis: str = "x") -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis=grid_axis, linestyle="--", alpha=0.35, color=GRID_GREY)


def plot_01_activation_funnel(
    df_funnel: pd.DataFrame,
    df_time: pd.DataFrame,
    df_early: pd.DataFrame,
) -> None:
    """Chart 1: Activation funnel & early breadth milestones."""
    row = df_funnel.iloc[0]
    n_elig = int(row["eligible_accounts"])
    n_never = int(row["never_credited_365d_plus"])
    n_pay30 = int(row["first_payment_30d"])
    med_pay_days = int(round(float(df_time.loc[df_time["event"] == "first_payment", "median_days"].iloc[0])))
    early_90_n = int(df_early.loc[df_early["metric"] == "early_any_le_90d_waterfall_stage3", "accounts"].iloc[0])

    stages = [
        ("Eligible accounts\n(non-left-truncated, >=365d obs.)", n_elig, 1.0, NAVY),
        ("First customer credit <= 30d\n(all observed on day 0)", int(row["first_credit_30d"]), float(row["first_credit_30d_rate"]), NAVY),
        (f"First customer payment <= 30d*\n(median {med_pay_days}d; {n_pay30:,} by day 30)", n_pay30, float(row["first_payment_30d_rate"]), AMBER),
        ("Service breadth >= 2 groups*\n(days 0-90; non-nested)", int(row["breadth_2plus_90d"]), float(row["breadth_2plus_90d_rate"]), TEAL),
        ("Service breadth >= 3 groups\n(days 0-90)", int(row["breadth_3plus_90d"]), float(row["breadth_3plus_90d_rate"]), TEAL),
        (f"Second product: loan or card\n(days 0-365; {early_90_n} in days 0-90)", int(row["second_product_365d"]), float(row["second_product_365d_rate"]), SLATE),
    ]

    fig, ax = plt.subplots(figsize=(10.0, 5.2), dpi=200)
    y_pos = np.arange(len(stages))[::-1]
    rates = [s[2] * 100.0 for s in stages]
    colors = [s[3] for s in stages]
    labels = [s[0] for s in stages]

    ax.barh(y_pos, rates, height=0.58, color=colors, edgecolor="none", alpha=0.92)
    style_axes(ax, grid_axis="x")
    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels, fontsize=9)
    ax.set_xlim(0, 124)
    ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    ax.set_xlabel("Share of eligible accounts (%)", labelpad=6)

    for y, (_, cnt, rate, _) in zip(y_pos, stages):
        ax.text(
            rate * 100.0 + 1.5,
            y,
            f"{rate * 100:.1f}%  (n = {cnt:,})",
            va="center",
            ha="left",
            fontsize=9,
            fontweight="bold",
            color=DARK_TEXT,
        )

    fig.suptitle(
        "Activation & Early Service Breadth Milestones (Non-Nested Steps)",
        x=0.04,
        y=0.96,
        ha="left",
        fontsize=12.5,
        fontweight="bold",
    )
    fig.text(
        0.04,
        0.895,
        f"Denominator: n = {n_elig:,} non-left-truncated accounts with >=365d observable window (never credited >=365d: n = {n_never}).",
        fontsize=9,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.04,
        0.045,
        "*Non-nested: 30d payment covers days 0-30 payment groups only; 90d breadth covers days 0-90 across all customer breadth groups.",
        fontsize=8,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.04,
        0.015,
        "Source: outputs/03_activation_funnel.csv, 03_funnel_denominator_reconciliation.csv | Berka / PKDD'99 (1993-1998), grain = account",
        fontsize=8,
        color=SLATE,
        ha="left",
    )
    fig.subplots_adjust(left=0.31, right=0.96, top=0.84, bottom=0.16)
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHART_DIR / "01_activation_funnel.png", dpi=200)
    plt.close(fig)


def plot_02_cohort_active_rate(
    df_matrix: pd.DataFrame,
    df_pooled: pd.DataFrame,
    df_sens: pd.DataFrame,
) -> None:
    """Chart 2: Pooled & cohort-year M0-M12 active rate + sensitivity."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 5.0), dpi=200, sharey=True)

    # Cohort-year aggregated lines
    m_df = df_matrix.copy()
    m_df["cohort_year"] = pd.to_datetime(m_df["cohort_month"]).dt.year
    yr_agg = (
        m_df.groupby(["cohort_year", "month_index"], as_index=False)[
            ["eligible_accounts", "active_accounts"]
        ]
        .sum()
    )
    yr_agg["active_rate"] = yr_agg["active_accounts"] / yr_agg["eligible_accounts"]

    yr_colors = {
        1993: "#94A3B8",
        1994: "#64748B",
        1995: "#93C5FD",
        1996: TEAL,
        1997: AMBER,
    }
    for yr, grp in yr_agg.groupby("cohort_year"):
        ax1.plot(
            grp["month_index"],
            grp["active_rate"] * 100.0,
            color=yr_colors.get(int(yr), LIGHT_GREY),
            linewidth=1.3,
            alpha=0.8,
            label=f"{int(yr)} cohort",
        )

    ax1.plot(
        df_pooled["month_index"],
        df_pooled["active_rate"] * 100.0,
        color=NAVY,
        linewidth=2.6,
        marker="o",
        markersize=4.5,
        label="Pooled headline",
        zorder=5,
    )
    style_axes(ax1, grid_axis="y")
    ax1.set_title("A. Pooled & Cohort-Year Active Rate (M0-M12)", loc="left", fontsize=10.5, fontweight="bold")
    ax1.set_xlabel("Months since account opening (M_k)")
    ax1.set_ylabel("Monthly active rate (%)")
    ax1.set_xticks(range(0, 13, 2))
    ax1.set_ylim(92, 101.8)
    ax1.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))

    # Direct labels for M0, M3, M6, M12 on pooled curve (carefully offset)
    pooled_map = df_pooled.set_index("month_index")
    label_offsets = {0: (0.45, -1.6), 3: (0.0, -1.7), 6: (0.0, 0.85), 12: (-0.6, -1.9)}
    for m_idx, (dx, dy) in label_offsets.items():
        r = float(pooled_map.loc[m_idx, "active_rate"]) * 100.0
        ax1.text(
            m_idx + dx,
            r + dy,
            f"M{m_idx}: {r:.1f}%",
            fontsize=8,
            fontweight="bold",
            color=NAVY,
            ha="center",
        )
    ax1.legend(loc="lower left", frameon=False, fontsize=8, ncol=2)

    # Panel B: Sensitivity curves
    ax2.plot(
        df_sens["month_index"],
        df_sens["headline_cust_non_trunc"] * 100.0,
        color=NAVY,
        linewidth=2.4,
        marker="o",
        markersize=4,
        label="Headline: customer-initiated, non-trunc.",
    )
    ax2.plot(
        df_sens["month_index"],
        df_sens["sens_all_txns_non_trunc"] * 100.0,
        color=AMBER,
        linewidth=2.0,
        linestyle="--",
        marker="s",
        markersize=3.8,
        label="Sensitivity: all txns (incl. bank interest/fees)",
    )
    ax2.plot(
        df_sens["month_index"],
        df_sens["sens_cust_incl_trunc"] * 100.0,
        color=TEAL,
        linewidth=1.5,
        linestyle=":",
        label="Sensitivity: customer-initiated, incl. 4 trunc.",
    )
    style_axes(ax2, grid_axis="y")
    ax2.set_title("B. Sensitivity: Bank Postings & Left-Truncation", loc="left", fontsize=10.5, fontweight="bold")
    ax2.set_xlabel("Months since account opening (M_k)")
    ax2.set_xticks(range(0, 13, 2))
    ax2.legend(loc="lower left", frameon=False, fontsize=8)

    n_min = int(df_pooled["eligible_accounts"].min())
    n_max = int(df_pooled["eligible_accounts"].max())
    pooled_min_pct = float(df_pooled["active_rate"].min()) * 100.0
    pooled_max_pct = float(df_pooled["active_rate"].max()) * 100.0
    yr_min_pct = float(yr_agg["active_rate"].min()) * 100.0
    fig.suptitle(
        f"Cohort Monthly Active Rate (M0-M12): Pooled {pooled_min_pct:.1f}%-{pooled_max_pct:.1f}% (Cohort-Years >={yr_min_pct:.1f}%)",
        x=0.04,
        y=0.96,
        ha="left",
        fontsize=12.5,
        fontweight="bold",
    )
    fig.text(
        0.04,
        0.895,
        f"Censoring-safe denominators: n = {n_max:,} (M0-M11) to n = {n_min:,} (M12). Active = >=1 customer-initiated txn in month (NOT churn; y-axis starts at 92%).",
        fontsize=8.8,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.04,
        0.02,
        "Source: outputs/02_pooled_active_rate.csv, 02_cohort_active_rate_matrix.csv, 02_sensitivity_pooled_active_rate.csv | Berka / PKDD'99 (1993-1998)",
        fontsize=8,
        color=SLATE,
        ha="left",
    )
    fig.subplots_adjust(left=0.07, right=0.97, top=0.81, bottom=0.14, wspace=0.08)
    fig.savefig(CHART_DIR / "02_cohort_active_rate.png", dpi=200)
    plt.close(fig)


def plot_03_breadth_vs_engagement(
    df_eng: pd.DataFrame,
    df_dorm: pd.DataFrame,
) -> None:
    """Chart 3: Breadth vs active months 4-12, product adoption 91-365d, and 180d dormancy."""
    merged = df_eng.merge(
        df_dorm[["breadth_90d_bucket", "dormant_180d_accounts", "dormant_180d_rate"]],
        on="breadth_90d_bucket",
        how="left",
    )
    order = {"1": 0, "2": 1, "3_plus": 2}
    merged["sort_key"] = merged["breadth_90d_bucket"].map(order)
    merged = merged.sort_values("sort_key").reset_index(drop=True)

    x_labels = ["1 group", "2 groups", "3+ groups"]
    x = np.arange(len(merged))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.0, 5.0), dpi=200)

    # Panel A: Avg active months 4-12
    bars = ax1.bar(x, merged["avg_active_months_4_12"], width=0.52, color=[SLATE, NAVY, TEAL], alpha=0.92)
    style_axes(ax1, grid_axis="y")
    ax1.set_title("A. Active Calendar Months (Days 91-365, max = 10)", loc="left", fontsize=10.5, fontweight="bold")
    ax1.set_xticks(x)
    ax1.set_xticklabels(x_labels)
    ax1.set_xlabel("Early service breadth bucket (days 0-90)")
    ax1.set_ylabel("Mean active calendar months")
    ax1.set_ylim(0, 11.2)
    for bar, (_, r) in zip(bars, merged.iterrows()):
        val = float(r["avg_active_months_4_12"])
        n_acc = int(r["accounts"])
        ax1.text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.22,
            f"{val:.2f}\n(n = {n_acc:,})",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
        )

    # Panel B: 91-365d product adoption vs 180d dormancy
    w = 0.36
    b_adopt = ax2.bar(
        x - w / 2,
        merged["product_adoption_91_365_rate"] * 100.0,
        width=w,
        color=NAVY,
        label="Product adoption (days 91-365)",
    )
    b_dorm = ax2.bar(
        x + w / 2,
        merged["dormant_180d_rate"] * 100.0,
        width=w,
        color=AMBER,
        label="180d dormancy at data end (not churn)",
    )
    style_axes(ax2, grid_axis="y")
    ax2.set_title("B. Subsequent Product Adoption vs. 180d Dormancy", loc="left", fontsize=10.5, fontweight="bold")
    ax2.set_xticks(x)
    ax2.set_xticklabels(x_labels)
    ax2.set_xlabel("Early service breadth bucket (days 0-90)")
    ax2.set_ylabel("Share of accounts (%)")
    ax2.set_ylim(0, 29.0)
    ax2.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))

    for bar, (_, r) in zip(b_adopt, merged.iterrows()):
        val = float(r["product_adoption_91_365_rate"]) * 100.0
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.5,
            f"{val:.1f}%",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color=NAVY,
        )
    for bar, (_, r) in zip(b_dorm, merged.iterrows()):
        val = float(r["dormant_180d_rate"]) * 100.0
        d_cnt = int(r["dormant_180d_accounts"])
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            val + 0.5,
            f"{val:.1f}%\n({d_cnt})",
            ha="center",
            va="bottom",
            fontsize=8,
            fontweight="bold",
            color=AMBER,
        )
    ax2.legend(loc="upper left", frameon=False, fontsize=8.5)

    n_tot = int(merged["accounts"].sum())
    min_m = float(merged["avg_active_months_4_12"].min())
    max_m = float(merged["avg_active_months_4_12"].max())
    r_b1 = float(merged.loc[merged["breadth_90d_bucket"] == "1", "product_adoption_91_365_rate"].iloc[0]) * 100.0
    r_b3 = float(merged.loc[merged["breadth_90d_bucket"] == "3_plus", "product_adoption_91_365_rate"].iloc[0]) * 100.0
    mult_b3 = r_b3 / r_b1
    fig.suptitle(
        "Early Service Breadth (Days 0-90) vs. Engagement, Adoption & Dormancy (Associational)",
        x=0.04,
        y=0.96,
        ha="left",
        fontsize=12.5,
        fontweight="bold",
    )
    fig.text(
        0.04,
        0.895,
        f"Non-left-truncated accounts with >=365d observable window (n = {n_tot:,}; breadth = 0 has n = 0). Active months range {min_m:.2f}-{max_m:.2f} while adoption rises {mult_b3:.1f}x ({r_b1:.1f}% -> {r_b3:.1f}%).",
        fontsize=8.8,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.04,
        0.02,
        "Source: outputs/03_breadth_vs_engagement.csv, 02_dormancy_by_breadth.csv | Berka / PKDD'99 (1993-1998), grain = account",
        fontsize=8,
        color=SLATE,
        ha="left",
    )
    fig.subplots_adjust(left=0.07, right=0.97, top=0.81, bottom=0.14, wspace=0.22)
    fig.savefig(CHART_DIR / "03_breadth_vs_engagement.png", dpi=200)
    plt.close(fig)


def plot_04_segment_adoption_ci(
    df_seg: pd.DataFrame,
    df_base: pd.DataFrame,
    df_waterfall: pd.DataFrame,
) -> None:
    """Chart 4: Segment adoption rates with Wilson 95% CIs and small-cell flags."""
    base_rate = float(df_base["adoption_rate_any"].iloc[0]) * 100.0
    n_landmark = int(df_base["landmark_accounts"].iloc[0])
    early_n = int(df_waterfall.loc[df_waterfall["waterfall_stage"] == "3_early_adopter_le_90d", "accounts"].iloc[0])

    seg_labels = {
        "A_broad_and_regular_inflow": "A: Broad (>=3) & regular inflow (>=3m)",
        "B_recurring_bill_payer": "B: Recurring bill / insurance payer",
        "C_single_service": "C: Single service (breadth <= 1)",
        "D_distressed_exclude_from_credit": "D: Distressed (exclude from credit)",
        "E_other": "E: Other (mostly breadth = 2)",
    }
    order = [
        "A_broad_and_regular_inflow",
        "B_recurring_bill_payer",
        "E_other",
        "C_single_service",
        "D_distressed_exclude_from_credit",
    ]
    df_p = df_seg.set_index("segment").loc[order].reset_index()

    fig, ax = plt.subplots(figsize=(11.8, 5.3), dpi=200)
    y_pos = np.arange(len(df_p))[::-1]
    rates = df_p["adoption_rate_any"].values * 100.0
    lo_err = rates - df_p["ci_any_low"].values * 100.0
    hi_err = df_p["ci_any_high"].values * 100.0 - rates

    ax.axvline(base_rate, color=SLATE, linestyle="--", linewidth=1.3, zorder=2)
    ax.text(
        base_rate + 1.0,
        1.5,
        f"Base rate: {base_rate:.2f}% (n = {n_landmark:,})",
        fontsize=8.5,
        color=SLATE,
        fontweight="bold",
        va="center",
    )

    for y, (_, r), rate, le, he in zip(y_pos, df_p.iterrows(), rates, lo_err, hi_err):
        is_small = bool(r["small_cell_flag"])
        seg = r["segment"]
        if seg == "A_broad_and_regular_inflow":
            col = NAVY
        elif seg == "D_distressed_exclude_from_credit":
            col = AMBER
        elif is_small:
            col = AMBER
        else:
            col = TEAL

        ax.errorbar(
            rate,
            y,
            xerr=[[le], [he]],
            fmt="o",
            color=col,
            ecolor=col,
            elinewidth=2.0,
            capsize=4,
            markersize=7.5,
            markerfacecolor="white" if is_small else col,
            markeredgewidth=1.8,
            zorder=4,
        )
        ci_l = float(r["ci_any_low"]) * 100.0
        ci_h = float(r["ci_any_high"]) * 100.0
        n_acc = int(r["accounts"])
        k_acc = int(r["adopted_any"])
        share = float(r["share_of_landmark"]) * 100.0
        small_note = "  [SMALL n < 30]" if is_small else ""
        ax.text(
            73.0,
            y,
            f"{rate:5.1f}% [{ci_l:4.1f}-{ci_h:4.1f}%] | {k_acc}/{n_acc:,} ({share:.1f}%){small_note}",
            va="center",
            ha="left",
            fontsize=8.5,
            color=AMBER if is_small else DARK_TEXT,
            fontweight="bold" if (seg == "A_broad_and_regular_inflow" or is_small) else "normal",
        )

    style_axes(ax, grid_axis="x")
    ax.spines["bottom"].set_bounds(0, 70)
    ax.set_yticks(y_pos)
    ax.set_yticklabels([seg_labels[s] for s in df_p["segment"]], fontsize=9)
    ax.set_ylim(-0.6, len(df_p) - 0.35)
    ax.set_xlim(-2, 134)
    ax.set_xticks([0, 15, 30, 45, 60, 70])
    ax.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    ax.set_xlabel("Second-product adoption rate in days 91-455 (Wilson 95% CI)", labelpad=6)

    fig.suptitle(
        "Landmark 90 Rule Segments vs. Second-Product Adoption (Loan or Card, Days 91-455)",
        x=0.04,
        y=0.96,
        ha="left",
        fontsize=12.5,
        fontweight="bold",
    )
    fig.text(
        0.04,
        0.895,
        f"Denominator: n = {n_landmark:,} landmark-eligible accounts (features 0-90d, outcomes 91-455d; early adopters <=90d: n = {early_n}). Hollow markers flag n < 30.",
        fontsize=8.8,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.04,
        0.02,
        "Source: outputs/04_landmark90_by_segment.csv, 04_landmark90_base_rates.csv | Berka / PKDD'99 (1993-1998), grain = account",
        fontsize=8,
        color=SLATE,
        ha="left",
    )
    fig.subplots_adjust(left=0.27, right=0.98, top=0.83, bottom=0.14)
    fig.savefig(CHART_DIR / "04_segment_adoption_ci.png", dpi=200)
    plt.close(fig)


def plot_05_priority_score_calibration(
    df_score: pd.DataFrame,
    df_base: pd.DataFrame,
) -> None:
    """Chart 5: Priority score calibration vs observed adoption (showing non-monotonicity)."""
    base_rate = float(df_base["adoption_rate_any"].iloc[0]) * 100.0
    n_landmark = int(df_base["landmark_accounts"].iloc[0])

    df_s = df_score.sort_values("priority_score").reset_index(drop=True)
    x = df_s["priority_score"].values
    rates = df_s["adoption_rate_any"].values * 100.0
    lo_err = rates - df_s["ci_any_low"].values * 100.0
    hi_err = df_s["ci_any_high"].values * 100.0 - rates

    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(9.8, 5.8),
        dpi=200,
        sharex=True,
        gridspec_kw={"height_ratios": [2.2, 1.0]},
    )

    ax1.axhline(base_rate, color=SLATE, linestyle="--", linewidth=1.2, zorder=2)
    ax1.text(
        x.max() + 0.35,
        base_rate + 1.0,
        f"Base: {base_rate:.2f}%",
        fontsize=8.2,
        color=SLATE,
        ha="right",
        fontweight="bold",
    )
    ax1.plot(x, rates, color=LIGHT_GREY, linewidth=1.4, zorder=3)

    for xi, (_, r), rate, le, he in zip(x, df_s.iterrows(), rates, lo_err, hi_err):
        is_small = bool(r["small_cell_flag"])
        col = AMBER if is_small else NAVY
        ax1.errorbar(
            xi,
            rate,
            yerr=[[le], [he]],
            fmt="o",
            color=col,
            ecolor=col,
            elinewidth=1.8,
            capsize=4,
            markersize=7,
            markerfacecolor="white" if is_small else col,
            markeredgewidth=1.8,
            zorder=4,
        )
        ci_hi = float(r["ci_any_high"]) * 100.0
        ci_lo = float(r["ci_any_low"]) * 100.0
        n_acc = int(r["accounts"])
        tag = f"{rate:.1f}%\n(n={n_acc:,}*)" if is_small else f"{rate:.1f}%\n(n={n_acc:,})"
        if int(xi) == 2:
            y_text = ci_lo - 1.6
            va_align = "top"
        else:
            y_text = ci_hi + 2.0
            va_align = "bottom"
        ax1.text(
            xi,
            y_text,
            tag,
            ha="center",
            va=va_align,
            fontsize=8.2,
            color=AMBER if is_small else DARK_TEXT,
            fontweight="bold",
        )

    style_axes(ax1, grid_axis="y")
    ax1.set_ylabel("Adoption rate, days 91-455 (%)")
    ax1.set_ylim(-2, 69)
    ax1.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    ax1.set_title(
        "A. Observed Adoption Rate with Wilson 95% CI (Non-Monotonic at Scores 2 and 4)",
        loc="left",
        fontsize=10.2,
        fontweight="bold",
    )

    # Bottom panel: account counts
    bar_cols = [AMBER if bool(s) else TEAL for s in df_s["small_cell_flag"]]
    bars = ax2.bar(x, df_s["accounts"], width=0.55, color=bar_cols, alpha=0.9)
    style_axes(ax2, grid_axis="y")
    ax2.set_ylabel("Accounts (n)")
    ax2.set_xlabel("Heuristic Priority Score (days 0-90 features)")
    ax2.set_xticks(x)
    ax2.set_ylim(0, max(df_s["accounts"]) * 1.25)
    for bar, n_acc in zip(bars, df_s["accounts"]):
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            int(n_acc) + 80,
            f"{int(n_acc):,}",
            ha="center",
            va="bottom",
            fontsize=8.2,
            color=DARK_TEXT,
        )

    fig.suptitle(
        "Priority Score Calibration vs. Second-Product Adoption (Landmark 90)",
        x=0.05,
        y=0.96,
        ha="left",
        fontsize=12.5,
        fontweight="bold",
    )
    small_parts = [
        f"score {int(r['priority_score'])}: n = {int(r['accounts'])}"
        for _, r in df_s.loc[df_s["small_cell_flag"]].iterrows()
    ]
    small_summary = "; ".join(small_parts)
    fig.text(
        0.05,
        0.90,
        f"Landmark-eligible accounts (n = {n_landmark:,}). *Hollow amber markers flag small cells ({small_summary}). Heuristic score only.",
        fontsize=8.8,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.05,
        0.015,
        "Source: outputs/04_landmark90_by_priority_score.csv, 04_landmark90_base_rates.csv | Berka / PKDD'99 (1993-1998), grain = account",
        fontsize=8,
        color=SLATE,
        ha="left",
    )
    fig.subplots_adjust(left=0.09, right=0.96, top=0.84, bottom=0.12, hspace=0.22)
    fig.savefig(CHART_DIR / "05_priority_score_calibration.png", dpi=200)
    plt.close(fig)


def run_phase01_from_raw(con: duckdb.DuckDBPyConnection) -> None:
    """Execute sql/00 and sql/01 from data/raw/ and assert all DQ gates."""
    raw_required = [
        "account.csv",
        "client.csv",
        "disp.csv",
        "order.csv",
        "trans.csv",
        "loan.csv",
        "card.csv",
        "district.csv",
    ]
    raw_dir = REPO_ROOT / "data" / "raw"
    for fname in raw_required:
        assert (raw_dir / fname).exists(), f"Missing raw file: {raw_dir / fname}"

    run_sql_file_statements(con, SQL_DIR / "00_staging_duckdb.sql")
    res_01 = run_sql_file_statements(con, SQL_DIR / "01_data_quality_checks.sql")
    assert len(res_01) == 20, f"Expected 20 SELECTs in 01, got {len(res_01)}"

    # 1) Row counts
    df_counts = res_01[0]
    assert (df_counts["observed_rows"] == df_counts["expected_rows"]).all(), (
        f"Row count mismatch:\n{df_counts}"
    )
    # 2) PK duplicates
    assert int(res_01[1]["duplicated_keys"].sum()) == 0, "Duplicate PKs detected"
    # 3) FK orphans
    assert int(res_01[2]["orphan_rows"].sum()) == 0, "FK orphans detected"
    # 4) NULL dates
    df_dates = res_01[3].iloc[0]
    for col in [
        "accounts_null_opened_date",
        "trans_null_date",
        "loans_null_date",
        "cards_null_issued_date",
    ]:
        assert int(df_dates[col]) == 0, f"Non-zero NULL dates in {col}"
    # 6) Trans before opening
    assert int(res_01[6]["trans_before_opening"].iloc[0]) == 0
    # 7) Unmapped Czech codes
    assert len(res_01[7]) == 0, f"Unmapped codes found:\n{res_01[7]}"
    # 8) OWNER structure
    assert int(res_01[11]["accounts_without_owner"].iloc[0]) == 0
    # 10) Multiple loans
    assert int(res_01[16]["accounts_with_multiple_loans"].iloc[0]) == 0
    # 11) Pre-opening product events
    assert int(res_01[17]["pre_opening_events"].sum()) == 0


def export_phase4(
    con: duckdb.DuckDBPyConnection,
    p3: dict[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    """Execute SQL 05 and export all 9 Phase 4 risk-guardrail CSVs with Wilson CIs."""
    tables: dict[str, pd.DataFrame] = {}

    res_05 = run_sql_file_statements(con, SQL_DIR / "05_risk_guardrails.sql")
    assert len(res_05) == 8, f"Expected 8 SELECTs in 05, got {len(res_05)}"

    # 1) Loan status distribution
    status_labels = {
        "A": "A: Finished OK",
        "B": "B: Finished unpaid",
        "C": "C: Running OK",
        "D": "D: Running in debt",
    }
    df_status = res_05[0].copy()
    df_status.insert(1, "status_label", df_status["loan_status"].map(status_labels))
    df_status["total_loans"] = int(df_status["loans"].sum())
    df_status = add_wilson_columns(df_status, "loans", "total_loans", "ci_share")
    assert int(df_status["loans"].sum()) == 682
    save_csv(df_status, "05_loan_status_distribution.csv")
    tables["05_loan_status_distribution.csv"] = df_status

    # 2) Overall finished-loan bad rate
    df_bad = res_05[1].copy()
    df_bad.insert(
        5,
        "running_loans_excluded",
        df_bad["running_ok_c"] + df_bad["running_in_debt_d"],
    )
    df_bad = add_wilson_columns(df_bad, "finished_unpaid_b", "finished_loans", "ci_bad_rate")
    df_bad["trouble_bd_loans"] = df_bad["finished_unpaid_b"] + df_bad["running_in_debt_d"]
    df_bad = add_wilson_columns(df_bad, "trouble_bd_loans", "total_loans", "ci_bd")
    assert int(df_bad["total_loans"].iloc[0]) == 682
    assert int(df_bad["finished_loans"].iloc[0]) == 234
    assert int(df_bad["finished_unpaid_b"].iloc[0]) == 31
    assert int(df_bad["running_in_debt_d"].iloc[0]) == 45
    save_csv(df_bad, "05_finished_loan_bad_rate.csv")
    tables["05_finished_loan_bad_rate.csv"] = df_bad

    # 3) Bad rate by time-to-loan bucket
    df_ttl = res_05[2].copy()
    df_ttl = add_wilson_columns(df_ttl, "finished_unpaid_b", "finished_loans", "ci_bad_rate")
    df_ttl["trouble_bd_loans"] = df_ttl["finished_unpaid_b"] + df_ttl["running_in_debt_d"]
    df_ttl = add_wilson_columns(df_ttl, "trouble_bd_loans", "loans", "ci_bd")
    df_ttl["small_cell_flag"] = df_ttl["finished_loans"] < 30
    assert len(df_ttl) == 4
    assert int(df_ttl["loans"].sum()) == 682
    assert int(df_ttl["finished_loans"].sum()) == 234
    assert int(df_ttl["finished_unpaid_b"].sum()) == 31
    save_csv(df_ttl, "05_bad_rate_by_time_to_loan.csv")
    tables["05_bad_rate_by_time_to_loan.csv"] = df_ttl

    # 4) Early 90d distress vs loan outcome (landmark population)
    df_early = res_05[3].copy()
    df_early = add_wilson_columns(df_early, "finished_unpaid_b", "finished_loans", "ci_bad_rate")
    df_early["trouble_bd_loans"] = df_early["finished_unpaid_b"] + df_early["running_in_debt_d"]
    df_early = add_wilson_columns(df_early, "trouble_bd_loans", "adopted_loans", "ci_bd")
    df_early["small_cell_flag"] = df_early["adopted_loans"] < 30
    expected_adopted_loans = int(p3["04_landmark90_base_rates.csv"]["adopted_loan"].iloc[0])
    assert len(df_early) == 2
    assert int(df_early["adopted_loans"].sum()) == expected_adopted_loans == 408
    save_csv(df_early, "05_early_distress_vs_loan_outcome.csv")
    tables["05_early_distress_vs_loan_outcome.csv"] = df_early

    # 5) Strictly pre-loan distress vs loan outcome (all 682 loans)
    df_pre = res_05[4].copy()
    df_pre = add_wilson_columns(df_pre, "finished_unpaid_b", "finished_loans", "ci_bad_rate")
    df_pre["trouble_bd_loans"] = df_pre["finished_unpaid_b"] + df_pre["running_in_debt_d"]
    df_pre = add_wilson_columns(df_pre, "trouble_bd_loans", "loans", "ci_bd")
    df_pre["small_cell_flag"] = df_pre["finished_loans"] < 30
    assert len(df_pre) == 2
    assert int(df_pre["loans"].sum()) == 682
    assert int(df_pre["finished_loans"].sum()) == 234
    assert int(df_pre["finished_unpaid_b"].sum()) == 31
    assert int(df_pre["running_in_debt_d"].sum()) == 45
    save_csv(df_pre, "05_pre_loan_distress_vs_outcome.csv")
    tables["05_pre_loan_distress_vs_outcome.csv"] = df_pre

    # 6) Day-90 exclusion rule sizing (reconciles with Segment D)
    df_excl = res_05[5].copy()
    df_excl.insert(
        4,
        "eligible_after_exclusion",
        df_excl["landmark_accounts"] - df_excl["excluded_from_credit_cross_sell"],
    )
    df_excl = add_wilson_columns(
        df_excl, "excluded_from_credit_cross_sell", "landmark_accounts", "ci_excluded"
    )
    seg_d_n = int(
        p3["04_landmark90_by_segment.csv"]
        .loc[
            p3["04_landmark90_by_segment.csv"]["segment"] == "D_distressed_exclude_from_credit",
            "accounts",
        ]
        .iloc[0]
    )
    assert int(df_excl["excluded_from_credit_cross_sell"].iloc[0]) == seg_d_n == 2
    save_csv(df_excl, "05_exclusion_rule_sizing.csv")
    tables["05_exclusion_rule_sizing.csv"] = df_excl

    # 7) Multi-horizon exclusion sizing (0-90d -> full observed window)
    df_mh = res_05[6].copy()
    df_mh = add_wilson_columns(df_mh, "excluded_accounts", "landmark_accounts", "ci_excluded")
    assert len(df_mh) == 4
    assert int(df_mh.loc[df_mh["horizon"] == "0_90d", "excluded_accounts"].iloc[0]) == seg_d_n
    save_csv(df_mh, "05_exclusion_rule_multi_horizon.csv")
    tables["05_exclusion_rule_multi_horizon.csv"] = df_mh

    # 8) Portfolio sanction interest & negative balance by calendar year
    df_yr = res_05[7].sort_values("calendar_year").reset_index(drop=True)
    assert len(df_yr) == 6
    save_csv(df_yr, "05_portfolio_distress_by_year.csv")
    tables["05_portfolio_distress_by_year.csv"] = df_yr

    # 9) Diagnostic timing of distress relative to loan disbursement
    post_loan_sql = """
    WITH loan_tx AS (
        SELECT
            l.loan_id,
            l.account_id,
            l.loan_status,
            l.loan_date,
            COALESCE(
                AVG(CASE WHEN t.days_since_opening BETWEEN 0 AND 90
                         THEN CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0.0 END END),
                0.0
            ) AS neg_share_90d,
            COALESCE(
                MAX(CASE WHEN t.days_since_opening BETWEEN 0 AND 90
                          AND t.service_group = 'sanction_interest' THEN 1 ELSE 0 END),
                0
            ) AS sanction_90d,
            COALESCE(
                AVG(CASE WHEN t.trans_date < l.loan_date
                         THEN CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0.0 END END),
                0.0
            ) AS neg_share_pre,
            COALESCE(
                MAX(CASE WHEN t.trans_date < l.loan_date
                          AND t.service_group = 'sanction_interest' THEN 1 ELSE 0 END),
                0
            ) AS sanction_pre,
            COALESCE(
                MAX(CASE WHEN t.service_group = 'sanction_interest' THEN 1 ELSE 0 END),
                0
            ) AS ever_sanction,
            COALESCE(
                MAX(CASE WHEN t.balance_after < 0 THEN 1 ELSE 0 END),
                0
            ) AS ever_neg_balance
        FROM stg_loan l
        LEFT JOIN fct_trans t ON t.account_id = l.account_id
        GROUP BY 1, 2, 3, 4
    )
    SELECT
        loan_status,
        COUNT(*) AS loans,
        COUNT(*) FILTER (WHERE neg_share_90d > 0.10 OR sanction_90d = 1) AS distress_0_90d_accounts,
        COUNT(*) FILTER (WHERE neg_share_pre > 0.10 OR sanction_pre = 1) AS pre_loan_distress_accounts,
        COUNT(*) FILTER (WHERE ever_sanction = 1) AS ever_sanction_accounts,
        COUNT(*) FILTER (WHERE ever_neg_balance = 1) AS ever_neg_balance_accounts
    FROM loan_tx
    GROUP BY 1
    ORDER BY 1;
    """
    df_timing = con.execute(post_loan_sql).fetchdf()
    assert int(df_timing["loans"].sum()) == 682
    assert int(df_timing["pre_loan_distress_accounts"].sum()) == 29
    save_csv(df_timing, "05_post_loan_distress_timing.csv")
    tables["05_post_loan_distress_timing.csv"] = df_timing

    # 10) Loan status & bad rate across Landmark 90 segments (408 landmark loans)
    seg_loans_sql = """
    WITH segmented AS (
        SELECT
            lm.account_id,
            CASE
                WHEN lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1
                    THEN 'D_distressed_exclude_from_credit'
                WHEN lm.breadth_90d >= 3 AND lm.credit_months_90d >= 3
                    THEN 'A_broad_and_regular_inflow'
                WHEN lm.has_bill_payment_90d = 1 OR lm.has_insurance_90d = 1
                    THEN 'B_recurring_bill_payer'
                WHEN lm.breadth_90d <= 1
                    THEN 'C_single_service'
                ELSE 'E_other'
            END AS segment,
            lm.adopted_loan
        FROM landmark90 lm
    )
    SELECT
        s.segment,
        COUNT(*) AS landmark_accounts,
        SUM(s.adopted_loan) AS adopted_loans,
        SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status = 'A' THEN 1 ELSE 0 END) AS finished_ok_a,
        SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status = 'B' THEN 1 ELSE 0 END) AS finished_unpaid_b,
        SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status = 'C' THEN 1 ELSE 0 END) AS running_ok_c,
        SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status = 'D' THEN 1 ELSE 0 END) AS running_in_debt_d,
        SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status IN ('A', 'B') THEN 1 ELSE 0 END)
            AS finished_loans,
        ROUND(
            SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status = 'B' THEN 1.0 ELSE 0.0 END)
            / NULLIF(SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status IN ('A', 'B') THEN 1 ELSE 0 END), 0),
            4
        ) AS bad_rate_finished,
        SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status IN ('B', 'D') THEN 1 ELSE 0 END)
            AS trouble_bd_loans,
        ROUND(
            SUM(CASE WHEN s.adopted_loan = 1 AND l.loan_status IN ('B', 'D') THEN 1.0 ELSE 0.0 END)
            / NULLIF(SUM(s.adopted_loan), 0),
            4
        ) AS trouble_bd_share
    FROM segmented s
    LEFT JOIN stg_loan l ON l.account_id = s.account_id AND s.adopted_loan = 1
    GROUP BY 1
    ORDER BY 1;
    """
    df_seg_loans = con.execute(seg_loans_sql).fetchdf()
    df_seg_loans = add_wilson_columns(
        df_seg_loans, "finished_unpaid_b", "finished_loans", "ci_bad_rate"
    )
    df_seg_loans = add_wilson_columns(
        df_seg_loans, "trouble_bd_loans", "adopted_loans", "ci_bd"
    )
    df_seg_loans["small_cell_finished_flag"] = df_seg_loans["finished_loans"] < 30
    seg_l_idx = df_seg_loans.set_index("segment")
    assert int(df_seg_loans["adopted_loans"].sum()) == 408
    assert int(seg_l_idx.loc["A_broad_and_regular_inflow", "adopted_loans"]) == 154
    assert int(seg_l_idx.loc["A_broad_and_regular_inflow", "finished_loans"]) == 60
    assert int(seg_l_idx.loc["A_broad_and_regular_inflow", "finished_unpaid_b"]) == 9
    assert int(seg_l_idx.loc["A_broad_and_regular_inflow", "trouble_bd_loans"]) == 15
    tables["05_segment_loan_outcomes.csv"] = save_csv(df_seg_loans, "05_segment_loan_outcomes.csv")

    return tables


def plot_06_risk_guardrails(p4: dict[str, pd.DataFrame]) -> None:
    """Chart 6: Finished-loan bad rate with Wilson 95% CIs & multi-horizon exclusion sizing."""
    df_bad = p4["05_finished_loan_bad_rate.csv"]
    df_ttl = p4["05_bad_rate_by_time_to_loan.csv"]
    df_pre = p4["05_pre_loan_distress_vs_outcome.csv"]
    df_mh = p4["05_exclusion_rule_multi_horizon.csv"]
    df_yr = p4["05_portfolio_distress_by_year.csv"]

    overall_rate = float(df_bad["bad_rate_finished_loans"].iloc[0]) * 100.0
    overall_lo = float(df_bad["ci_bad_rate_low"].iloc[0]) * 100.0
    overall_hi = float(df_bad["ci_bad_rate_high"].iloc[0]) * 100.0
    overall_k = int(df_bad["finished_unpaid_b"].iloc[0])
    overall_n = int(df_bad["finished_loans"].iloc[0])
    running_n = int(df_bad["running_loans_excluded"].iloc[0])
    running_c = int(df_bad["running_ok_c"].iloc[0])
    running_d = int(df_bad["running_in_debt_d"].iloc[0])

    r_91 = df_ttl.loc[df_ttl["time_to_loan_bucket"] == "91_365d"].iloc[0]
    r_1y = df_ttl.loc[df_ttl["time_to_loan_bucket"] == "1_2y"].iloc[0]
    r_no_pre = df_pre.loc[df_pre["pre_loan_group"] == "no_pre_loan_distress_rule"].iloc[0]
    r_pre = df_pre.loc[df_pre["pre_loan_group"] == "pre_loan_distress_rule"].iloc[0]

    panel_a_rows = [
        (
            "Overall finished (A+B)",
            overall_rate,
            overall_lo,
            overall_hi,
            f"{overall_rate:.1f}% [{overall_lo:.1f}-{overall_hi:.1f}%] ({overall_k}/{overall_n})",
            NAVY,
            False,
        ),
        (
            "91-365d to loan",
            float(r_91["bad_rate_finished"]) * 100.0,
            float(r_91["ci_bad_rate_low"]) * 100.0,
            float(r_91["ci_bad_rate_high"]) * 100.0,
            f"{float(r_91['bad_rate_finished'])*100:.1f}% [{float(r_91['ci_bad_rate_low'])*100:.1f}-{float(r_91['ci_bad_rate_high'])*100:.1f}%] ({int(r_91['finished_unpaid_b'])}/{int(r_91['finished_loans'])})",
            TEAL,
            False,
        ),
        (
            "1-2y to loan",
            float(r_1y["bad_rate_finished"]) * 100.0,
            float(r_1y["ci_bad_rate_low"]) * 100.0,
            float(r_1y["ci_bad_rate_high"]) * 100.0,
            f"{float(r_1y['bad_rate_finished'])*100:.1f}% [{float(r_1y['ci_bad_rate_low'])*100:.1f}-{float(r_1y['ci_bad_rate_high'])*100:.1f}%] ({int(r_1y['finished_unpaid_b'])}/{int(r_1y['finished_loans'])})",
            TEAL,
            False,
        ),
        (
            "No pre-loan distress",
            float(r_no_pre["bad_rate_finished"]) * 100.0,
            float(r_no_pre["ci_bad_rate_low"]) * 100.0,
            float(r_no_pre["ci_bad_rate_high"]) * 100.0,
            f"{float(r_no_pre['bad_rate_finished'])*100:.1f}% [{float(r_no_pre['ci_bad_rate_low'])*100:.1f}-{float(r_no_pre['ci_bad_rate_high'])*100:.1f}%] ({int(r_no_pre['finished_unpaid_b'])}/{int(r_no_pre['finished_loans'])})",
            SLATE,
            False,
        ),
        (
            "Pre-loan distress*\n(n = 29 loans total)",
            float(r_pre["bad_rate_finished"]) * 100.0,
            float(r_pre["ci_bad_rate_low"]) * 100.0,
            float(r_pre["ci_bad_rate_high"]) * 100.0,
            f"{float(r_pre['bad_rate_finished'])*100:.1f}% [{float(r_pre['ci_bad_rate_low'])*100:.1f}-{float(r_pre['ci_bad_rate_high'])*100:.1f}%] ({int(r_pre['finished_unpaid_b'])}/{int(r_pre['finished_loans'])})",
            AMBER,
            True,
        ),
    ]

    fig, (ax1, ax2) = plt.subplots(
        1,
        2,
        figsize=(11.5, 5.0),
        dpi=200,
        gridspec_kw={"width_ratios": [1.35, 1.0]},
    )

    y_pos = np.arange(len(panel_a_rows))[::-1]
    ax1.axvline(overall_rate, color=SLATE, linestyle="--", linewidth=1.2, zorder=2)

    for y, (lbl, rate, lo, hi, txt, col, is_small) in zip(y_pos, panel_a_rows):
        ax1.errorbar(
            rate,
            y,
            xerr=[[rate - lo], [hi - rate]],
            fmt="o",
            color=col,
            ecolor=col,
            elinewidth=2.0,
            capsize=4,
            markersize=7.0,
            markerfacecolor="white" if is_small else col,
            markeredgewidth=1.8,
            zorder=4,
        )
        if is_small:
            # Place label to the left of the whisker so it stays inside the axis cleanly
            ax1.text(
                lo - 2.5,
                y,
                txt,
                va="center",
                ha="right",
                fontsize=8.0,
                color=AMBER,
                fontweight="bold",
            )
        else:
            ax1.text(
                hi + 2.2,
                y,
                txt,
                va="center",
                ha="left",
                fontsize=8.0,
                color=DARK_TEXT,
                fontweight="bold" if lbl.startswith("Overall") else "normal",
            )

    style_axes(ax1, grid_axis="x")
    ax1.set_yticks(y_pos)
    ax1.set_yticklabels([r[0] for r in panel_a_rows], fontsize=8.5)
    ax1.set_xlim(0, 105)
    ax1.set_ylim(-0.95, len(panel_a_rows) - 0.4)
    ax1.set_xticks([0, 20, 40, 60, 80, 100])
    ax1.xaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    ax1.set_xlabel("Finished-loan bad rate B / (A + B), Wilson 95% CI")
    ax1.set_title("A. Finished-Loan Bad Rate by Timing & Pre-Loan Distress", loc="left", fontsize=10.2, fontweight="bold")
    ax1.text(
        2.0,
        -0.78,
        f"0-90d & >2y: n = 0 loans | {running_n} running loans ({running_c} C, {running_d} D) excluded (maturity bias).",
        fontsize=7.6,
        color=SUB_TEXT,
        ha="left",
        va="center",
    )

    # Panel B: Multi-horizon credit exclusion prevalence in landmark90
    horizon_labels = {
        "0_90d": "0-90d\n(Seg D)",
        "0_180d": "0-180d",
        "0_365d": "0-365d",
        "full_observed_window": "Full window",
    }
    df_mh_s = df_mh.sort_values("horizon_order").reset_index(drop=True)
    x_b = np.arange(len(df_mh_s))
    shares_pct = df_mh_s["excluded_share"].values * 100.0
    bar_cols = [AMBER, TEAL, TEAL, NAVY]
    bars = ax2.bar(x_b, shares_pct, width=0.52, color=bar_cols, alpha=0.92)
    style_axes(ax2, grid_axis="y")
    ax2.set_xticks(x_b)
    ax2.set_xticklabels([horizon_labels[h] for h in df_mh_s["horizon"]], fontsize=8.5)
    ax2.set_ylim(0, 8.6)
    ax2.yaxis.set_major_formatter(mtick.PercentFormatter(decimals=0))
    ax2.set_ylabel("Accounts meeting distress rule (%)")
    ax2.set_xlabel(f"Observation horizon from opening (n = {int(df_mh_s['landmark_accounts'].iloc[0]):,})")
    ax2.set_title("B. Multi-Horizon Credit Exclusion Prevalence", loc="left", fontsize=10.2, fontweight="bold")

    for bar, (_, r) in zip(bars, df_mh_s.iterrows()):
        pct = float(r["excluded_share"]) * 100.0
        cnt = int(r["excluded_accounts"])
        ax2.text(
            bar.get_x() + bar.get_width() / 2,
            pct + 0.18,
            f"{pct:.2f}%\n(n={cnt})",
            ha="center",
            va="bottom",
            fontsize=8.0,
            fontweight="bold",
            color=AMBER if r["horizon"] == "0_90d" else DARK_TEXT,
        )

    yr_1993 = df_yr.loc[df_yr["calendar_year"] == 1993].iloc[0]
    yr_1998 = df_yr.loc[df_yr["calendar_year"] == 1998].iloc[0]
    callout_text = (
        f"Portfolio distress context (all 4,500 accts):\n"
        f"Sanction-hit accts: {int(yr_1993['accounts_hit'])} (1993) -> {int(yr_1998['accounts_hit'])} (1998)\n"
        f"Neg-balance txn share: {float(yr_1993['negative_balance_share'])*100:.2f}% -> {float(yr_1998['negative_balance_share'])*100:.2f}%\n"
        f"Running loans: {running_n} ({running_c} C, {running_d} D)"
    )
    ax2.text(
        0.04,
        0.95,
        callout_text,
        transform=ax2.transAxes,
        va="top",
        ha="left",
        fontsize=7.6,
        color=DARK_TEXT,
        bbox=dict(boxstyle="round,pad=0.4", facecolor="#F8FAFC", edgecolor=LIGHT_GREY, linewidth=0.9),
    )

    total_loans_n = int(df_bad["total_loans"].iloc[0])
    pre_total_n = int(r_pre["loans"])
    pre_fin_n = int(r_pre["finished_loans"])
    fig.suptitle(
        f"Credit Risk Guardrails: Finished-Loan Bad Rate ({overall_rate:.1f}%) & Multi-Horizon Exclusion Sizing",
        x=0.04,
        y=0.96,
        ha="left",
        fontsize=12.2,
        fontweight="bold",
    )
    fig.text(
        0.04,
        0.895,
        f"Finished loans B/(A+B) = {overall_k}/{overall_n} (95% CI {overall_lo:.1f}%-{overall_hi:.1f}%; N = {total_loans_n:,} total loans). *Hollow amber marker flags small cell (finished n = {pre_fin_n} of {pre_total_n} distressed loans).",
        fontsize=8.6,
        color=SUB_TEXT,
        ha="left",
    )
    fig.text(
        0.04,
        0.02,
        "Source: outputs/05_finished_loan_bad_rate.csv, 05_bad_rate_by_time_to_loan.csv, 05_pre_loan_distress_vs_outcome.csv, 05_exclusion_rule_multi_horizon.csv, 05_portfolio_distress_by_year.csv",
        fontsize=7.6,
        color=SLATE,
        ha="left",
    )
    fig.subplots_adjust(left=0.17, right=0.97, top=0.81, bottom=0.15, wspace=0.23)
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHART_DIR / "06_risk_guardrails.png", dpi=200)
    plt.close(fig)


def two_prop_z_sample_size(
    p1: float,
    mde_abs: float,
    alpha: float = 0.05,
    power: float = 0.80,
) -> int:
    """Two-sided two-proportion z-test sample size per arm (1:1 split)."""
    p2 = p1 + mde_abs
    p_bar = 0.5 * (p1 + p2)
    z_alpha = float(stats.norm.ppf(1.0 - alpha / 2.0))
    z_beta = float(stats.norm.ppf(power))
    num = (
        z_alpha * math.sqrt(2.0 * p_bar * (1.0 - p_bar))
        + z_beta * math.sqrt(p1 * (1.0 - p1) + p2 * (1.0 - p2))
    ) ** 2
    return int(math.ceil(num / ((p2 - p1) ** 2)))


def export_phase5_ab(
    con: duckdb.DuckDBPyConnection,
    p3: dict[str, pd.DataFrame],
) -> pd.DataFrame:
    """Compute and export Phase 5 A/B sample-size calibration scenarios."""
    ab_counts_sql = """
    WITH seg AS (
        SELECT
            lm.account_id,
            CASE
                WHEN lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1
                    THEN 'D_distressed_exclude_from_credit'
                WHEN lm.breadth_90d >= 3 AND lm.credit_months_90d >= 3
                    THEN 'A_broad_and_regular_inflow'
                WHEN lm.has_bill_payment_90d = 1 OR lm.has_insurance_90d = 1
                    THEN 'B_recurring_bill_payer'
                WHEN lm.breadth_90d <= 1
                    THEN 'C_single_service'
                ELSE 'E_other'
            END AS segment,
            lm.adopted_any_product,
            lm.adopted_loan,
            lm.adopted_card,
            COALESCE((
                SELECT MAX(CASE WHEN DATE_DIFF('day', lm.opened_date, p.event_date) BETWEEN 91 AND 180
                                THEN 1 ELSE 0 END)
                FROM product_events p
                WHERE p.account_id = lm.account_id
            ), 0) AS adopted_any_90d_post,
            COALESCE((
                SELECT MAX(CASE WHEN p.product = 'loan'
                                 AND DATE_DIFF('day', lm.opened_date, p.event_date) BETWEEN 91 AND 180
                                THEN 1 ELSE 0 END)
                FROM product_events p
                WHERE p.account_id = lm.account_id
            ), 0) AS adopted_loan_90d_post,
            COALESCE((
                SELECT MAX(CASE WHEN p.product = 'card'
                                 AND DATE_DIFF('day', lm.opened_date, p.event_date) BETWEEN 91 AND 180
                                THEN 1 ELSE 0 END)
                FROM product_events p
                WHERE p.account_id = lm.account_id
            ), 0) AS adopted_card_90d_post
        FROM landmark90 lm
    )
    SELECT
        segment,
        COUNT(*) AS n_accounts,
        SUM(adopted_any_90d_post) AS k_90d_any,
        SUM(adopted_loan_90d_post) AS k_90d_loan,
        SUM(adopted_card_90d_post) AS k_90d_card,
        SUM(adopted_any_product) AS k_365d_any,
        SUM(adopted_card) AS k_365d_card
    FROM seg
    GROUP BY 1
    ORDER BY 1;
    """
    df_seg_ab = con.execute(ab_counts_sql).fetchdf().set_index("segment")
    total_landmark_n = int(df_seg_ab["n_accounts"].sum())
    assert total_landmark_n == 4299

    n_seg_a = int(df_seg_ab.loc["A_broad_and_regular_inflow", "n_accounts"])
    k_seg_a_90 = int(df_seg_ab.loc["A_broad_and_regular_inflow", "k_90d_any"])
    k_seg_a_90_loan = int(df_seg_ab.loc["A_broad_and_regular_inflow", "k_90d_loan"])
    k_seg_a_90_card = int(df_seg_ab.loc["A_broad_and_regular_inflow", "k_90d_card"])
    k_seg_a_365 = int(df_seg_ab.loc["A_broad_and_regular_inflow", "k_365d_any"])
    k_seg_a_card = int(df_seg_ab.loc["A_broad_and_regular_inflow", "k_365d_card"])

    non_d = df_seg_ab.drop(index="D_distressed_exclude_from_credit")
    n_non_d = int(non_d["n_accounts"].sum())
    k_non_d_90 = int(non_d["k_90d_any"].sum())
    k_non_d_365 = int(non_d["k_365d_any"].sum())

    n_seg_e = int(df_seg_ab.loc["E_other", "n_accounts"])
    k_seg_e_365 = int(df_seg_ab.loc["E_other", "k_365d_any"])

    assert (n_seg_a, k_seg_a_90, k_seg_a_90_loan, k_seg_a_90_card, k_seg_a_365, k_seg_a_card) == (
        651,
        32,
        32,
        0,
        195,
        57,
    )
    assert (n_non_d, k_non_d_90, k_non_d_365) == (4297, 79, 617)
    assert (n_seg_e, k_seg_e_365) == (3359, 398)

    # Landmark cohort covers 60 opening months (1993-01 .. 1997-12, minus right-censored)
    berka_months = 60.0

    scenarios_spec = [
        # 90-day post-landmark scenarios (matching A/B primary metric: days 91-180; all 32 baseline events are loans)
        ("primary_90d_ab_metric", 90, "Segment A (breadth >= 3, inflow >= 3m)", "Pre-screened loan adoption (90d post-landmark; 0 cards in d91-180)", k_seg_a_90_loan, n_seg_a, 0.02, True, "outputs/04_landmark90_by_segment.csv"),
        ("primary_90d_ab_metric", 90, "Segment A (breadth >= 3, inflow >= 3m)", "Pre-screened loan adoption (90d post-landmark; 0 cards in d91-180)", k_seg_a_90_loan, n_seg_a, 0.03, True, "outputs/04_landmark90_by_segment.csv"),
        ("primary_90d_ab_metric", 90, "Segment A (breadth >= 3, inflow >= 3m)", "Pre-screened loan adoption (90d post-landmark; 0 cards in d91-180)", k_seg_a_90_loan, n_seg_a, 0.04, False, "outputs/04_landmark90_by_segment.csv"),
        ("upper_bound_90d_ab_metric", 90, "Segment A (breadth >= 3, inflow >= 3m)", "Pre-screened loan adoption (90d post-landmark; optimistic upper bound)", k_seg_a_90_loan, n_seg_a, 0.05, False, "outputs/04_landmark90_by_segment.csv"),
        ("primary_90d_ab_metric", 90, "Non-distressed landmark pool (A+B+C+E)", "Any second product (90d post-landmark)", k_non_d_90, n_non_d, 0.015, False, "outputs/04_landmark90_by_segment.csv + landmark90 91-180d"),
        ("primary_90d_ab_metric", 90, "Non-distressed landmark pool (A+B+C+E)", "Any second product (90d post-landmark)", k_non_d_90, n_non_d, 0.02, False, "outputs/04_landmark90_by_segment.csv + landmark90 91-180d"),
        # 365-day post-landmark reference scenarios (days 91-455)
        ("reference_365d_benchmark", 365, "Segment A (breadth >= 3, inflow >= 3m)", "Any second product (365d reference)", k_seg_a_365, n_seg_a, 0.03, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Segment A (breadth >= 3, inflow >= 3m)", "Any second product (365d reference)", k_seg_a_365, n_seg_a, 0.04, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Segment A (breadth >= 3, inflow >= 3m)", "Any second product (365d reference)", k_seg_a_365, n_seg_a, 0.05, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Segment A (breadth >= 3, inflow >= 3m)", "Any second product (365d reference)", k_seg_a_365, n_seg_a, 0.06, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Non-distressed landmark pool (A+B+C+E)", "Any second product (365d reference)", k_non_d_365, n_non_d, 0.02, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Non-distressed landmark pool (A+B+C+E)", "Any second product (365d reference)", k_non_d_365, n_non_d, 0.03, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Segment A (card fallback offer)", "Card adoption only (365d reference)", k_seg_a_card, n_seg_a, 0.03, False, "outputs/04_landmark90_by_segment.csv"),
        ("reference_365d_benchmark", 365, "Segment E (mid-breadth = 2)", "Any second product (365d reference)", k_seg_e_365, n_seg_e, 0.03, False, "outputs/04_landmark90_by_segment.csv"),
    ]

    rows: list[dict[str, object]] = []
    for idx, (win_role, win_days, pop, offer, k_val, n_val, mde_abs, is_rec, src) in enumerate(
        scenarios_spec, start=1
    ):
        p1 = k_val / n_val
        p2 = p1 + mde_abs
        n_arm = two_prop_z_sample_size(p1, mde_abs, alpha=0.05, power=0.80)
        tot_n = 2 * n_arm
        berka_arrivals = n_val / berka_months
        berka_enroll_mo = tot_n / berka_arrivals
        share_of_lm = n_val / total_landmark_n
        enroll_5k = tot_n / (5000.0 * share_of_lm)
        enroll_10k = tot_n / (10000.0 * share_of_lm)
        out_mo = 3.0 if win_days == 90 else 12.0
        rows.append(
            {
                "scenario_id": idx,
                "window_role": win_role,
                "outcome_window_days": win_days,
                "target_population": pop,
                "offer_scope": offer,
                "baseline_k": k_val,
                "baseline_n": n_val,
                "baseline_rate": round(p1, 4),
                "mde_abs_pp": round(mde_abs * 100.0, 2),
                "mde_rel_pct": round((mde_abs / p1) * 100.0, 1),
                "target_rate": round(p2, 4),
                "alpha_two_sided": 0.05,
                "power": 0.80,
                "n_per_arm": n_arm,
                "total_sample_n": tot_n,
                "berka_eligible_pool_n": n_val,
                "berka_monthly_arrivals": round(berka_arrivals, 2),
                "berka_enroll_months_est": round(berka_enroll_mo, 1),
                "enroll_months_at_5k_total_mo": round(enroll_5k, 2),
                "enroll_months_at_10k_total_mo": round(enroll_10k, 2),
                "outcome_window_months": out_mo,
                "total_test_months_at_10k_mo": round(enroll_10k + out_mo, 2),
                "is_primary_recommendation": is_rec,
                "source_csv": src,
            }
        )

    df_ab = pd.DataFrame(rows)
    save_csv(df_ab, "p5_ab_sample_size.csv")
    return df_ab


def export_phase6_pbi(
    con: duckdb.DuckDBPyConnection,
    p2: dict[str, pd.DataFrame],
    p3: dict[str, pd.DataFrame],
    p4: dict[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    """Export 6 normalized star-schema Power BI CSVs reconciling 100% to 02-05 CSVs."""
    pbi: dict[str, pd.DataFrame] = {}

    # 1) pbi_dim_account (4,500 rows)
    dim_acct_sql = """
    WITH last_cust AS (
        SELECT account_id, MAX(trans_date) AS last_cust_date
        FROM fct_trans
        WHERE is_customer_initiated
        GROUP BY 1
    ),
    early_events AS (
        SELECT
            a.account_id,
            MIN(CASE WHEN t.trans_type = 'credit' AND t.is_customer_initiated
                     THEN t.days_since_opening END) AS days_to_first_credit_all,
            MIN(CASE WHEN t.service_group IN ('transfer_out', 'bill_payment',
                                              'insurance_payment', 'cash_out',
                                              'card_withdrawal')
                     THEN t.days_since_opening END) AS days_to_first_payment_all
        FROM dim_account a
        LEFT JOIN fct_trans t
            ON t.account_id = a.account_id
           AND t.days_since_opening >= 0
        GROUP BY 1
    )
    SELECT
        a.account_id,
        CAST(a.opened_date AS VARCHAR) AS opened_date,
        CAST(DATE_TRUNC('month', a.opened_date) AS DATE) AS cohort_month,
        CAST(EXTRACT(YEAR FROM a.opened_date) AS INTEGER) AS cohort_year,
        a.statement_frequency,
        a.branch_district_id,
        a.branch_district_name,
        a.branch_region,
        a.branch_district_avg_salary,
        a.owner_gender,
        a.owner_age_at_opening,
        a.owner_age_band,
        a.is_left_truncated,
        (NOT a.is_left_truncated AND a.opened_date + INTERVAL 365 DAY <= b.data_end)
            AS is_funnel_eligible_365d,
        (NOT a.is_left_truncated AND a.opened_date + INTERVAL 270 DAY <= b.data_end)
            AS is_dormancy_eligible_270d,
        CASE
            WHEN a.is_left_truncated THEN '1_left_truncated'
            WHEN a.opened_date + INTERVAL 455 DAY > b.data_end THEN '2_right_censored_455d'
            WHEN EXISTS (
                SELECT 1 FROM product_events p
                WHERE p.account_id = a.account_id
                  AND DATE_DIFF('day', a.opened_date, p.event_date) <= 90
            ) THEN '3_early_adopter_le_90d'
            ELSE '4_landmark_eligible'
        END AS landmark_waterfall_stage,
        (lm.account_id IS NOT NULL) AS is_landmark_eligible,
        CASE WHEN fb.account_id IS NOT NULL AND fb.days_to_first_credit <= 30 THEN 1 ELSE 0 END
            AS first_credit_30d,
        CASE WHEN fb.account_id IS NOT NULL AND fb.days_to_first_payment <= 30 THEN 1 ELSE 0 END
            AS first_payment_30d,
        COALESCE(fb.days_to_first_credit, ee.days_to_first_credit_all) AS days_to_first_credit,
        COALESCE(fb.days_to_first_payment, ee.days_to_first_payment_all) AS days_to_first_payment,
        fb.breadth_90d,
        CASE
            WHEN fb.breadth_90d IS NULL THEN NULL
            WHEN fb.breadth_90d >= 3 THEN '3_plus'
            ELSE CAST(fb.breadth_90d AS VARCHAR)
        END AS breadth_90d_bucket,
        CASE WHEN fb.account_id IS NOT NULL
              AND fb.days_to_first_product BETWEEN 0 AND 365 THEN 1 ELSE 0 END
            AS second_product_365d,
        fb.active_months_4_12_approx,
        CASE
            WHEN NOT a.is_left_truncated
             AND a.opened_date + INTERVAL 270 DAY <= b.data_end
             AND (lc.last_cust_date IS NULL OR DATE_DIFF('day', lc.last_cust_date, b.data_end) >= 180)
                THEN 1 ELSE 0
        END AS is_dormant_180d
    FROM dim_account a
    CROSS JOIN dataset_bounds b
    LEFT JOIN funnel_base fb ON fb.account_id = a.account_id
    LEFT JOIN landmark90 lm  ON lm.account_id = a.account_id
    LEFT JOIN last_cust lc   ON lc.account_id = a.account_id
    LEFT JOIN early_events ee ON ee.account_id = a.account_id
    ORDER BY a.account_id;
    """
    df_dim_acct = con.execute(dim_acct_sql).fetchdf()
    assert len(df_dim_acct) == 4500
    assert int(df_dim_acct["is_left_truncated"].sum()) == 4
    assert int(df_dim_acct["is_funnel_eligible_365d"].sum()) == 4496
    assert int(df_dim_acct["is_dormancy_eligible_270d"].sum()) == 4496
    assert int(df_dim_acct["is_landmark_eligible"].sum()) == 4299
    assert int(df_dim_acct["first_credit_30d"].sum()) == 4496
    assert int(df_dim_acct["first_payment_30d"].sum()) == 947
    assert int(df_dim_acct["second_product_365d"].sum()) == 464
    assert int(df_dim_acct["is_dormant_180d"].sum()) == 16
    save_csv(df_dim_acct, "pbi_dim_account.csv")
    pbi["pbi_dim_account.csv"] = df_dim_acct

    # 2) pbi_fact_landmark90 (4,299 rows)
    fact_lm_sql = """
    WITH acct_horizons AS (
        SELECT
            lm.account_id,
            COALESCE(AVG(CASE WHEN t.days_since_opening BETWEEN 0 AND 365
                              THEN CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0.0 END END), 0.0)
                AS neg_share_365d,
            COALESCE(MAX(CASE WHEN t.days_since_opening BETWEEN 0 AND 365
                               AND t.service_group = 'sanction_interest' THEN 1 ELSE 0 END), 0)
                AS sanction_365d,
            COALESCE(AVG(CASE WHEN t.days_since_opening >= 0
                              THEN CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0.0 END END), 0.0)
                AS neg_share_full,
            COALESCE(MAX(CASE WHEN t.days_since_opening >= 0
                               AND t.service_group = 'sanction_interest' THEN 1 ELSE 0 END), 0)
                AS sanction_full
        FROM landmark90 lm
        LEFT JOIN fct_trans t ON t.account_id = lm.account_id
        GROUP BY 1
    ),
    segmented AS (
        SELECT
            lm.*,
            CASE
                WHEN lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1
                    THEN 'D_distressed_exclude_from_credit'
                WHEN lm.breadth_90d >= 3 AND lm.credit_months_90d >= 3
                    THEN 'A_broad_and_regular_inflow'
                WHEN lm.has_bill_payment_90d = 1 OR lm.has_insurance_90d = 1
                    THEN 'B_recurring_bill_payer'
                WHEN lm.breadth_90d <= 1
                    THEN 'C_single_service'
                ELSE 'E_other'
            END AS segment
        FROM landmark90 lm
    )
    SELECT
        s.account_id,
        CAST(s.cohort_year AS INTEGER) AS cohort_year,
        s.owner_age_band,
        s.breadth_90d,
        CASE WHEN s.breadth_90d >= 3 THEN '3_plus'
             ELSE CAST(s.breadth_90d AS VARCHAR) END AS breadth_90d_bucket,
        s.segment,
        CASE s.segment
            WHEN 'A_broad_and_regular_inflow' THEN 1
            WHEN 'B_recurring_bill_payer' THEN 2
            WHEN 'E_other' THEN 3
            WHEN 'C_single_service' THEN 4
            WHEN 'D_distressed_exclude_from_credit' THEN 5
        END AS segment_sort_order,
        s.priority_score,
        s.txn_count_90d,
        s.active_days_90d,
        s.credit_months_90d,
        ROUND(s.credit_amount_90d, 2) AS credit_amount_90d,
        ROUND(s.debit_amount_90d, 2) AS debit_amount_90d,
        ROUND(s.avg_balance_90d, 2) AS avg_balance_90d,
        ROUND(s.min_balance_90d, 2) AS min_balance_90d,
        ROUND(s.negative_balance_share_90d, 6) AS negative_balance_share_90d,
        s.has_sanction_interest_90d,
        s.has_bill_payment_90d,
        s.has_insurance_90d,
        s.has_transfer_in_90d,
        s.adopted_loan,
        s.adopted_card,
        s.adopted_any_product,
        COALESCE((
            SELECT MAX(CASE WHEN DATE_DIFF('day', s.opened_date, p.event_date) BETWEEN 91 AND 180
                            THEN 1 ELSE 0 END)
            FROM product_events p
            WHERE p.account_id = s.account_id
        ), 0) AS adopted_any_90d_post,
        s.active_months_4_12_approx,
        CASE WHEN s.negative_balance_share_90d > 0.10 OR s.has_sanction_interest_90d = 1
             THEN 1 ELSE 0 END AS is_excluded_credit,
        CASE WHEN ah.neg_share_365d > 0.10 OR ah.sanction_365d = 1
             THEN 1 ELSE 0 END AS is_excluded_credit_365d,
        CASE WHEN ah.neg_share_full > 0.10 OR ah.sanction_full = 1
             THEN 1 ELSE 0 END AS is_excluded_credit_full
    FROM segmented s
    JOIN acct_horizons ah ON ah.account_id = s.account_id
    ORDER BY s.account_id;
    """
    df_fact_lm = con.execute(fact_lm_sql).fetchdf()
    assert len(df_fact_lm) == 4299
    assert int(df_fact_lm["adopted_any_product"].sum()) == 617
    assert int(df_fact_lm["adopted_loan"].sum()) == 408
    assert int(df_fact_lm["adopted_card"].sum()) == 242
    assert int(df_fact_lm["is_excluded_credit"].sum()) == 2
    assert int(df_fact_lm["is_excluded_credit_365d"].sum()) == 86
    assert int(df_fact_lm["is_excluded_credit_full"].sum()) == 263
    save_csv(df_fact_lm, "pbi_fact_landmark90.csv")
    pbi["pbi_fact_landmark90.csv"] = df_fact_lm

    # 3) pbi_fact_loans (682 rows)
    fact_loans_sql = """
    WITH pre_distress AS (
        SELECT
            l.loan_id,
            COALESCE(AVG(CASE WHEN t.balance_after < 0 THEN 1.0 ELSE 0.0 END), 0.0)
                AS neg_share_pre,
            COALESCE(MAX(CASE WHEN t.service_group = 'sanction_interest' THEN 1 ELSE 0 END), 0)
                AS sanction_pre
        FROM stg_loan l
        LEFT JOIN fct_trans t
            ON t.account_id = l.account_id
           AND t.trans_date < l.loan_date
        GROUP BY 1
    )
    SELECT
        l.loan_id,
        l.account_id,
        CAST(l.loan_date AS VARCHAR) AS loan_date,
        l.loan_amount,
        l.duration_months,
        l.monthly_payment,
        l.loan_status,
        CASE WHEN l.loan_status IN ('A', 'B') THEN 1 ELSE 0 END AS is_finished_loan,
        CASE WHEN l.loan_status = 'B' THEN 1 ELSE 0 END AS is_bad_loan,
        CASE WHEN l.loan_status IN ('B', 'D') THEN 1 ELSE 0 END AS is_trouble_bd_loan,
        DATE_DIFF('day', a.opened_date, l.loan_date) AS days_open_to_loan,
        CASE
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 90  THEN '0_90d'
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 365 THEN '91_365d'
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 730 THEN '1_2y'
            ELSE 'over_2y'
        END AS time_to_loan_bucket,
        CASE
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 90  THEN 1
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 365 THEN 2
            WHEN DATE_DIFF('day', a.opened_date, l.loan_date) <= 730 THEN 3
            ELSE 4
        END AS time_to_loan_sort_order,
        a.is_left_truncated,
        CASE WHEN lm.account_id IS NOT NULL AND lm.adopted_loan = 1 THEN 1 ELSE 0 END
            AS is_landmark_loan,
        CASE WHEN lm.account_id IS NOT NULL
              AND (lm.negative_balance_share_90d > 0.10 OR lm.has_sanction_interest_90d = 1)
             THEN 1 ELSE 0 END AS has_distress_90d,
        CASE WHEN pd.neg_share_pre > 0.10 OR pd.sanction_pre = 1 THEN 1 ELSE 0 END
            AS has_pre_loan_distress
    FROM stg_loan l
    JOIN dim_account a ON a.account_id = l.account_id
    LEFT JOIN landmark90 lm ON lm.account_id = l.account_id
    JOIN pre_distress pd ON pd.loan_id = l.loan_id
    ORDER BY l.loan_id;
    """
    df_fact_loans = con.execute(fact_loans_sql).fetchdf()
    assert len(df_fact_loans) == 682
    assert int(df_fact_loans["is_finished_loan"].sum()) == 234
    assert int(df_fact_loans["is_bad_loan"].sum()) == 31
    assert int(df_fact_loans["is_trouble_bd_loan"].sum()) == 76
    assert int(df_fact_loans["is_landmark_loan"].sum()) == 408
    assert int(df_fact_loans["has_distress_90d"].sum()) == 0
    assert int(df_fact_loans["has_pre_loan_distress"].sum()) == 29
    save_csv(df_fact_loans, "pbi_fact_loans.csv")
    pbi["pbi_fact_loans.csv"] = df_fact_loans

    # 4) pbi_fact_cohort_monthly (779 rows)
    df_cohort_m = p2["02_cohort_active_rate_matrix.csv"].copy()
    df_cohort_m["cohort_month"] = pd.to_datetime(df_cohort_m["cohort_month"]).dt.strftime("%Y-%m-%d")
    df_cohort_m.insert(1, "cohort_year", pd.to_datetime(df_cohort_m["cohort_month"]).dt.year.astype(int))
    assert len(df_cohort_m) == 779
    save_csv(df_cohort_m, "pbi_fact_cohort_monthly.csv")
    pbi["pbi_fact_cohort_monthly.csv"] = df_cohort_m

    # 5) pbi_fact_calendar_monthly (72 rows)
    cal_distress_sql = """
    SELECT
        CAST(DATE_TRUNC('month', trans_date) AS DATE) AS calendar_month,
        COUNT(*) FILTER (WHERE service_group = 'sanction_interest') AS sanction_interest_rows,
        COUNT(*) FILTER (WHERE balance_after < 0) AS negative_balance_rows
    FROM fct_trans
    GROUP BY 1
    ORDER BY 1;
    """
    df_cal_d = con.execute(cal_distress_sql).fetchdf()
    df_cal = p2["02_calendar_activity.csv"].copy()
    df_cal["calendar_month"] = pd.to_datetime(df_cal["calendar_month"]).dt.strftime("%Y-%m-%d")
    df_cal_d["calendar_month"] = pd.to_datetime(df_cal_d["calendar_month"]).dt.strftime("%Y-%m-%d")
    df_cal = df_cal.merge(df_cal_d, on="calendar_month", how="left")
    df_cal.insert(1, "calendar_year", pd.to_datetime(df_cal["calendar_month"]).dt.year.astype(int))
    assert len(df_cal) == 72
    assert int(df_cal["sanction_interest_rows"].sum()) == int(
        p4["05_portfolio_distress_by_year.csv"]["sanction_interest_rows"].sum()
    )
    save_csv(df_cal, "pbi_fact_calendar_monthly.csv")
    pbi["pbi_fact_calendar_monthly.csv"] = df_cal

    # 6) pbi_fact_service_transitions (4 rows)
    df_trans = p2["03_service_transition_matrix.csv"].copy()
    assert len(df_trans) == 4
    assert int(df_trans["accounts"].sum()) == 4495
    save_csv(df_trans, "pbi_fact_service_transitions.csv")
    pbi["pbi_fact_service_transitions.csv"] = df_trans

    return pbi


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run Berka/PKDD'99 Phases 2-6 SQL exports, Wilson CIs, A/B sizing, PBI CSVs, and charts."
    )
    parser.add_argument(
        "--reuse-db",
        action="store_true",
        help="Reuse existing berka.duckdb instead of rebuilding cleanly from data/raw/ (prints a warning).",
    )
    parser.add_argument(
        "--from-raw",
        action="store_true",
        help="Force clean rebuild of berka.duckdb from data/raw/ (now the default behavior).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    os.chdir(REPO_ROOT)
    configure_style()

    rebuild = args.from_raw or not args.reuse_db or not DB_PATH.exists()
    if not rebuild:
        print(
            "WARNING: Reusing existing berka.duckdb (--reuse-db); sql/00 staging was not rebuilt from data/raw/.",
            file=sys.stderr,
        )
    else:
        for db_file in [DB_PATH, Path(f"{DB_PATH}.wal")]:
            if db_file.exists():
                db_file.unlink()

    con = duckdb.connect(str(DB_PATH))
    try:
        if rebuild:
            run_phase01_from_raw(con)
        p2 = export_phase2(con)
        p3 = export_phase3(con)
        p2["03_sipo_onboarding_timing.csv"] = export_sipo_onboarding_timing(con)
        p4 = export_phase4(con, p3)
        df_ab = export_phase5_ab(con, p3)
        pbi = export_phase6_pbi(con, p2, p3, p4)
    finally:
        con.close()

    plot_01_activation_funnel(
        p2["03_activation_funnel.csv"],
        p2["03_time_to_first_event.csv"],
        p3["04_early_adopters_summary.csv"],
    )
    plot_02_cohort_active_rate(
        p2["02_cohort_active_rate_matrix.csv"],
        p2["02_pooled_active_rate.csv"],
        p2["02_sensitivity_pooled_active_rate.csv"],
    )
    plot_03_breadth_vs_engagement(
        p2["03_breadth_vs_engagement.csv"],
        p2["02_dormancy_by_breadth.csv"],
    )
    plot_04_segment_adoption_ci(
        p3["04_landmark90_by_segment.csv"],
        p3["04_landmark90_base_rates.csv"],
        p3["04_landmark90_waterfall.csv"],
    )
    plot_05_priority_score_calibration(
        p3["04_landmark90_by_priority_score.csv"],
        p3["04_landmark90_base_rates.csv"],
    )
    plot_06_risk_guardrails(p4)
    print(
        f"Exported {len(p2)} Phase 2 CSVs, {len(p3)} Phase 3 CSVs, {len(p4)} Phase 4 CSVs, "
        f"1 Phase 5 A/B CSV ({len(df_ab)} rows), {len(pbi)} Phase 6 PBI CSVs, and 6 charts."
    )


if __name__ == "__main__":
    main()
