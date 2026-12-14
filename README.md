# Next-best-service targeting and risk guardrails (Berka / PKDD'99)

This project analyzes real Czech retail banking data (`1993-1998`, `4,500` accounts, `1,056,320` transactions, `682` loans, `892` payment cards) from the CC0 Kaggle mirror `marceloventura/the-berka-dataset`. It covers cohort retention, activation funnels, Landmark 90 targeting, credit risk guardrails, and prospective A/B test sizing.

## Key findings

1. Payment activation stalls while monthly activity stays near 100%. All `4,496 / 4,496` (`100.00%`) eligible accounts receive a customer credit on day 0, whereas `947 / 4,496` (`21.06%`) make an outgoing payment within 30 days (median `60` days). Pooled M0 to M12 monthly active rate remains `99.11%` to `100.00%`, and 180-day dormancy (`16 / 4,496 = 0.36%`) concentrates in single-service accounts (`4.41%` vs `0.00%` at breadth `3+`) (`outputs/03_activation_funnel.csv`, `outputs/02_dormancy_by_breadth.csv`).
2. Early breadth (`>= 3` groups) doubles adoption and outperforms the additive priority score. Among `4,299` landmark-eligible accounts, `Segment A` (`breadth >= 3` and `credit_months >= 3` in days 0 to 90, `n = 651`) adopts a loan or card in days 91 to 455 at `195 / 651 = 29.95%` (95% CI `26.56%` to `33.58%`), a `2.09x` descriptive lift over the `617 / 4,299 = 14.35%` base rate (`outputs/04_landmark90_by_segment.csv`).
3. Early distress is rare at day 90 (`2 / 4,299 = 0.05%`), yet finished loans default at `31 / 234 = 13.25%` (`95% CI 9.49%` to `18.19%`). Across all `682` loans, `29` borrowers had negative-balance (`> 10%`) or sanction-interest distress before `loan_date`, where finished default reaches `7 / 8 = 87.50%` (`outputs/05_finished_loan_bad_rate.csv`, `outputs/05_pre_loan_distress_vs_outcome.csv`). Credit offers therefore need continuous distress screening at offer time plus underwriting, and incremental lift needs a randomized A/B test (`430` per arm / `860` total at `+5.0 pp` MDE over a 90-day outcome window; `outputs/p5_ab_sample_size.csv`).

![Activation and early service breadth milestones](report/charts/01_activation_funnel.png)

Source: `outputs/03_activation_funnel.csv`, `outputs/03_funnel_denominator_reconciliation.csv`.

![Landmark 90 rule segments versus second-product adoption](report/charts/04_segment_adoption_ci.png)

Source: `outputs/04_landmark90_by_segment.csv`, `outputs/04_landmark90_base_rates.csv`.

![Credit risk guardrails: finished-loan bad rate and multi-horizon exclusion sizing](report/charts/06_risk_guardrails.png)

Source: `outputs/05_finished_loan_bad_rate.csv`, `outputs/05_bad_rate_by_time_to_loan.csv`, `outputs/05_pre_loan_distress_vs_outcome.csv`, `outputs/05_exclusion_rule_multi_horizon.csv`, `outputs/05_portfolio_distress_by_year.csv`.

## Repository deliverables

- `sql/00_staging_duckdb.sql` through `sql/05_risk_guardrails.sql`: raw parsing, Czech code mapping, DQ checks, cohort retention, activation funnel, Landmark 90 features/outcomes, and risk guardrails in DuckDB.
- `python/analyze_and_plot.py`: end-to-end runner (`--from-raw` optional), Wilson 95% CIs, stratified and 30/60/90 sensitivity tables, A/B sample-size calculator, 6 Power BI star-schema exports, and charts `01` to `06`.
- `outputs/*.csv`: `40` reproducible CSV tables (`02_*`, `03_*`, `04_*`, `05_*`, `p5_ab_sample_size.csv`, and `pbi_*.csv`).
- `report/01_data_quality.md`: Phase 1 DQ gate report and 3-account raw-to-landmark hand trace.
- `report/final_report.md`: full analysis report (Main Report and Appendix A to D).
- `report/recommendation_memo.md`: 1-page targeting, risk-guardrail, and A/B experiment memo.
- `report/powerbi_measures.md`: star-schema relationships, calculated column, DAX measures, and 3-page visual layout for `power bi/berka-bank.pbix`.
- `power bi/berka-bank.pbix` and `power bi/berka-bank.pdf`: 3-page Power BI dashboard and static PDF export built on `outputs/pbi_*.csv`.
- `report/interview_qa.md`: 2-minute narrative and 7 technical Q&As.

## Reproduction steps

1. Download the Berka / PKDD'99 dataset from Kaggle (`https://www.kaggle.com/datasets/marceloventura/the-berka-dataset`, CC0), create `data/raw/` if it does not exist, and extract all 8 CSVs (`account.csv`, `client.csv`, `disp.csv`, `order.csv`, `trans.csv`, `loan.csv`, `card.csv`, `district.csv`) into `data/raw/`.
2. Create the Python 3.12 environment and install dependencies:

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe duckdb pandas matplotlib scipy
```

3. Rebuild `berka.duckdb`, run the DQ gate (`00` -> `01`), execute `02` through `05`, and regenerate all `40` CSVs and `6` charts cleanly from `data/raw/`:

```powershell
.\.venv\Scripts\python.exe python\analyze_and_plot.py --from-raw
```

To run SQL `02` through `05` against an existing `berka.duckdb`, omit `--from-raw`.

## Public repository cleanup note

Local execution scaffolding files (`AGENTS.md`, `HANDOFF.md`, `ANTIGRAVITY_PROMPT.md`, `README-plan.md`, `TASKS.md`), raw Kaggle CSVs (`data/raw/*.csv`), the local DuckDB database (`*.duckdb`), and `.venv/` are excluded in `.gitignore` so the public repository contains only reproducible analytical code, exported tables, charts, Power BI dashboard files, and reports.
