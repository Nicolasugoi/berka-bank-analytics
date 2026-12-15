# Next-best-service targeting and risk guardrails (Berka / PKDD'99)

This project applies a fintech e-wallet product-analytics workflow (multi-service activation, Landmark 90 cross-sell targeting, credit risk guardrails, and A/B test sizing) to real Czech retail banking data (`1993-1998`, `4,500` accounts, `1,056,320` transactions, `682` loans, `892` payment cards) from the CC0 Kaggle mirror `marceloventura/the-berka-dataset`. The data reflects 1990s Czech banking rather than a live digital wallet, so it works as an empirical analogue for targeting and experiment design.

## Main findings

1. Monthly activity hits a `99%+` ceiling, while payment activation and third-service breadth separate accounts. Across `4,496` eligible accounts, pooled M0 to M12 customer-initiated active rates stay between `99.11%` (`4,456 / 4,496` at M1) and `100.00%` (`4,496 / 4,496` at M0), and `78.18%` (`3,515 / 4,496`) stop at 2 services (most often `cash_in -> cash_out` at `2,896 / 4,495 = 64.43%`). Discrimination appears in 30-day outgoing payment activation (`947 / 4,496 = 21.06%`, median `60` days), reaching `>= 3` service groups within 90 days (`686 / 4,496 = 15.26%`), and 180-day dormancy among single-service accounts (`13 / 295 = 4.41%` vs `0 / 686 = 0.00%` at breadth `3+`) (`outputs/03_activation_funnel.csv`, `outputs/02_dormancy_by_breadth.csv`).
2. Reaching `>= 3` service groups in days 0 to 90 is associated with twice the base adoption rate (`29.92%` vs `14.35%`) and avoids the additive priority-score inversion. Among `4,299` landmark-eligible accounts, `breadth >= 3` (`n = 655`) adopts a loan or card in days 91 to 455 at `196 / 655 = 29.92%` (`95% CI 26.54%` to `33.54%`, `2.08x` lift). Its pre-specified operational rule, `Segment A` (`breadth >= 3`, `credit_months >= 3`, no day-90 distress; `n = 651`), converts at `195 / 651 = 29.95%` (`95% CI 26.56%` to `33.58%`, `2.09x` lift) and avoids the `score = 2` inversion (`10.62%` vs `13.73%` at `score = 1`) caused by `50+` pension accounts. Separately, `Segment E` (`n = 3,359`) organically starts `SIPO` bill payments after day 90 (`2,575 / 3,359 = 76.66%` in days 91 to 365, median day `151`; `outputs/04_landmark90_by_segment.csv`, `outputs/03_sipo_onboarding_timing.csv`).
3. Day-90 distress flags `2 / 4,299` (`0.05%`) accounts, whereas pre-loan distress (`trans_date < loan_date`) identifies high credit loss across `682` loans. Finished loans default at `31 / 234 = 13.25%` (`95% CI 9.49%` to `18.19%`), and `Segment A` loans default at `9 / 60 = 15.00%` finished (`15 / 154 = 9.74%` status `B` or `D`). Across all `682` loans, `29` borrowers had negative-balance (`> 10%`) or sanction-interest distress before `loan_date`, where `26 / 29 = 89.66%` end unpaid or in debt (`B + D`, vs `50 / 653 = 7.66%` without pre-loan distress; `7 / 8 = 87.50%` finished, `n < 30`). Credit targeting therefore pairs offer-time `Segment D` screening with underwriting, tested via a 1:1 Day-91 A/B experiment of a pre-screened loan invitation (`32 / 651 = 4.92%` 90-day baseline, `2,186` to `1,047` per arm for `+2.0 pp` to `+3.0 pp` MDE; `outputs/05_pre_loan_distress_vs_outcome.csv`, `outputs/p5_ab_sample_size.csv`).

![Activation and early service breadth milestones](report/charts/01_activation_funnel.png)

Source: `outputs/03_activation_funnel.csv`, `outputs/03_funnel_denominator_reconciliation.csv`.

![Landmark 90 rule segments versus second-product adoption](report/charts/04_segment_adoption_ci.png)

Source: `outputs/04_landmark90_by_segment.csv`, `outputs/04_landmark90_base_rates.csv`.

![Credit risk guardrails: finished-loan bad rate and multi-horizon exclusion sizing](report/charts/06_risk_guardrails.png)

Source: `outputs/05_finished_loan_bad_rate.csv`, `outputs/05_bad_rate_by_time_to_loan.csv`, `outputs/05_pre_loan_distress_vs_outcome.csv`, `outputs/05_exclusion_rule_multi_horizon.csv`, `outputs/05_portfolio_distress_by_year.csv`.

## Power BI dashboard preview

The 3-page interactive workbook lives in `power bi/berka-bank.pbix`, with a static export in `power bi/berka-bank.pdf` and page renders under `power bi/pics/`: [Page 1 (KPI & Funnel)](power%20bi/pics/berka-bank-01.png), [Page 2 (Cohort Retention & Service Breadth)](power%20bi/pics/berka-bank-02.png), and [Page 3 (Landmark 90 & Risk Guardrails)](power%20bi/pics/berka-bank-03.png).

![Power BI dashboard page 1: activation funnel and activity](power%20bi/pics/berka-bank-01.png)

Source: `outputs/pbi_dim_account.csv`, `outputs/pbi_fact_landmark90.csv`, `outputs/pbi_fact_loans.csv`, `outputs/pbi_fact_cohort_monthly.csv`, `outputs/pbi_fact_calendar_monthly.csv`, `outputs/pbi_fact_service_transitions.csv`.

## Repository deliverables

- `sql/00_staging_duckdb.sql` through `sql/05_risk_guardrails.sql`: raw parsing, Czech code mapping, DQ checks, cohort retention, activation funnel, Landmark 90 features and outcomes, and risk guardrails in DuckDB.
- `python/analyze_and_plot.py`: end-to-end runner rebuilding `berka.duckdb` cleanly from `data/raw/` by default (`--reuse-db` optional), computing Wilson 95% CIs, stratified and 30/60/90 sensitivity tables, A/B sample-size scenarios, 6 Power BI star-schema CSVs, and charts `01` to `06`.
- `requirements.txt` and `LICENSE`: pinned Python 3.12 dependencies (`duckdb==2.0.1`, `pandas==3.1.2`, `matplotlib==3.11.2`, `scipy==1.18.1`) and MIT code license (raw Berka data is separately licensed CC0 1.0).
- `outputs/*.csv`: `42` reproducible CSV tables (`02_*`, `03_*`, `04_*`, `05_*`, `p5_ab_sample_size.csv`, and `pbi_*.csv`).
- `report/01_data_quality.md`: Phase 1 DQ gate report and 3-account raw-to-landmark hand trace.
- `report/final_report.md`: full analysis report (Main Report and Appendix A to D).
- `report/recommendation_memo.md`: 1-page targeting, risk-guardrail, and A/B experiment memo.
- `report/powerbi_measures.md`: star-schema relationships, calculated column, DAX measures, and 3-page visual layout for `power bi/berka-bank.pbix`.
- `power bi/berka-bank.pbix`, `power bi/berka-bank.pdf`, and `power bi/pics/`: 3-page Power BI dashboard, PDF export, and page screenshots built on `outputs/pbi_*.csv`.
- `report/interview_qa.md`: 2-minute narrative and 7 technical Q&As.
- `report/review_response.md`: point-by-point technical rebuttal and revision log from external repository review.

## Reproduction steps

1. Download the Berka / PKDD'99 dataset from Kaggle (`https://www.kaggle.com/datasets/marceloventura/the-berka-dataset`, CC0), create `data/raw/` if it does not exist, and extract all 8 CSVs (`account.csv`, `client.csv`, `disp.csv`, `order.csv`, `trans.csv`, `loan.csv`, `card.csv`, `district.csv`) into `data/raw/`.
2. Create a Python 3.12 environment and install pinned dependencies from `requirements.txt`:

Windows (PowerShell):

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

macOS / Linux (bash):

```bash
uv venv .venv --python 3.12
uv pip install --python .venv/bin/python -r requirements.txt
```

3. Rebuild `berka.duckdb` cleanly from `data/raw/` (`sql/00` -> `sql/05`) and regenerate all `42` CSVs and `6` charts:

Windows (PowerShell):

```powershell
.\.venv\Scripts\python.exe python\analyze_and_plot.py
```

macOS / Linux (bash):

```bash
.venv/bin/python python/analyze_and_plot.py
```

Pass `--reuse-db` (with a warning printed to stderr) only when iterating on downstream queries without re-running `sql/00` staging.

## Public repository cleanup note

Local execution scaffolding files (`AGENTS.md`, `HANDOFF.md`, `ANTIGRAVITY_PROMPT.md`, `README-plan.md`, `TASKS.md`), raw Kaggle CSVs (`data/raw/*.csv`), the local DuckDB database (`*.duckdb`), and `.venv/` are excluded in `.gitignore` so the public repository contains only reproducible analytical code, exported tables, charts, Power BI dashboard files, and reports.
