# MSME Receivables Decision Lab

This repository is historically named **CashFlow-QA**. Its active project is the MSME Receivables Decision Lab, a research-grade simulator for comparing receivables decisions under cash-flow constraints.

**Status (2026-12-01):** the v0.2.0 research prototype is complete and merged to `main`, with CI on Ubuntu and Windows.

- **Gate v1** returned GO on shortfall days, with a cost caveat.
- **Gate v2 (cost-bounded)** returned **NO-GO**. The optimizer is far cheaper in total economic cost than policies that finance everything, but it is not reliably cheaper than the simple gap-sized financing baselines. Its follow-up planning raised cost.

The next steps are restricting follow-ups (gate v3) and validation on real data. See the [v2 result](docs/implementation-gate-result-v2.md), the [project quality review](docs/project-quality-review.md) and the [handoff](docs/CODEX_HANDOFF_MSME_RECEIVABLES_DECISION_LAB.md).

## What the project does

The project helps answer:

> When customer payments may be delayed, how do waiting, follow-up, or assumed financing terms affect an SME's cash balance and minimum cash buffer?

It models invoices, operating obligations, opening cash, a minimum cash buffer, payment timing, and assumed financing offers. It is a decision-support and research tool; it does not lend money, apply for financing, move money, or connect to TReDS or bank systems.

## Current implementation

- Typed Pydantic finance and simulation models (version 0.2.0, policy version `decision-lab-v3`).
- Daily cash-flow simulator with **four actions**: wait, follow-up (probabilistic success, optional cost, never before the due date), TReDS (without recourse, due-day tenor) and OD/other financing (with recourse, realized tenor), plus portfolio facility limits. See [Financing model assumptions](docs/financing-model-assumptions.md).
- **Nine policies**: references `wait` and `follow_up_all`; baselines `largest_first`, `earliest_due_first` (oldest overdue first), `highest_delay_risk_first`, `cash_threshold` (reactive 30-day treasurer) and `follow_up_plus_largest_first`; the timing-aware `optimizer` (v2) and its `optimizer_finance_only` ablation. Both registered optimizers use the gate-calibrated configuration (risk quantile 0.75, shortfall penalty rate 1.0 a year), which is also the `OptimizerConfig()` default.
- **Evidence table** (per action: financing cost, minimum cash, shortfall days, receivables accelerated) and per-invoice counterfactuals against the recommended plan.
- **Grounded explanations**: deterministic templates whose every number is checked against engine facts; "Insufficient evidence" when buyer history is thin; an optional injected LLM paraphraser is rejected if it adds numbers. No LLM SDK.
- **CSV input** for receivables (with leakage-safe buyer-history derivation), obligations, financing and settings; see [CSV input format](docs/csv-input-format.md) and `examples/`.
- Paired out-of-sample evaluation (shortfall days, minimum cash, cost, unnecessary financing, liquidity gained, decision stability, shock sensitivity) and a pre-registered **implementation gate**.
- FastAPI routes for the demo, structured comparison, evidence and CSV comparison.
- Reproducible benchmarks, failure-case analysis, objective sensitivity experiments, and regression tests.
- Timestamp-aware historical-data contract and rolling-origin payment-timing backtest.
- A reproducible invoice-lateness classifier and days-late regressor using a chronological holdout.

The first public invoice data experiment uses the educational IBM Finance Factoring late-payment history listing. It has 2,466 invoice rows, 100 anonymized customer IDs and settlement outcomes, but it has no open invoices, cash balances, partial-payment history, record-time timestamps, obligations or financing offers. Treat it as a learning benchmark only; the data's provenance and redistribution terms have not been independently verified. The raw file is not included in the repository. Details and exploratory metrics are in [Public Invoice Data Experiment](docs/public-invoice-data-experiment.md).

The first exploratory classifier achieved ROC-AUC 0.854 on a chronological holdout; a days-late regressor achieved 2.19 days MAE versus a 2.29-day median baseline. These figures require reproduction from the exact downloaded CSV before publication and are not evidence of real-world generalization. The model excludes post-outcome columns and only uses prior invoices settled by each prediction date, but it assumes settlement information became observable on the settlement date because the source lacks recorded-at timestamps.

## Implementation gate result

The pre-registered gate ([protocol](docs/implementation-gate-protocol.md), [result](docs/implementation-gate-result.md)) returned **GO** (re-run after the tester and code-review fixes with the same protocol and seeds; identical numbers) on 24 synthetic 13-week portfolios (100 to 1,000 invoices) with 100 paired payment realizations each. Against all five baselines the calibrated optimizer had fewer cash-shortfall days (mean difference -8.1 to -21.8 days per realization, bootstrap CIs below zero) and passed the non-inferiority and consistency checks. It earned the GO through lower shortfall, not lower cost: it spent more than four of the five baselines (+63% to +316% total action cost) and financed more than strictly needed. The pre-registered criteria put no limit on cost once shortfall falls by at least a day; a post-hoc check on non-gate seeds (recorded in the result's analyst notes) found that naive "finance every feasible invoice" policies also meet every GO criterion, at even higher cost. The GO therefore shows lower shortfall than the five baselines, not cost efficiency. Follow-up was not exercised in this gate: every portfolio's follow-up success probability was below the planning quantile, so the optimizer planned no follow-ups and the finance-only ablation is uninformative. The CLI and API use the same calibrated optimizer configuration that earned the GO. The data are synthetic and drawn from the same model family the policies plan with, so the GO licenses further prototype work only; it is not evidence of real-world performance.

### Gate protocol v2 (cost-bounded): NO-GO

[Protocol v2](docs/implementation-gate-protocol-v2.md) was pre-registered before any v2 run; the [result](docs/implementation-gate-result-v2.md) is NO-GO.

- **What changed from v1:**
  - Shortfalls are priced (J = action cost + 36% a year on rupee-days below the buffer, with robustness checks at 24% and 60%).
  - Two "finance everything" comparators were added.
  - Follow-up success probabilities were widened so follow-up is actually planned.
  - The run used fresh seeds.
- **Where the optimizer won.** It had lower total economic cost than both over-financing policies (by about INR 0.6M–1.3M per realization), than `follow_up_plus_largest_first` and than `earliest_due_first`.
- **Where it was not shown to win.** Against `largest_first`, `highest_delay_risk_first` and `cash_threshold`, the confidence interval crosses zero, and against two of them it loses at the 24% price.
- **Follow-up and the ablation.** Follow-up planning added cost. The finance-only ablation passed against 6 of 7 comparators.
- **v1 on fresh seeds.** The v1 criteria applied to the v2 pairs also give NO-GO, so the v1 GO did not replicate on fresh seeds.

The optimizer reduces shortfall days reliably, but it is not shown to be cost-efficient against simple financing baselines. Further optimizer work needs a new pre-registered protocol.

The historical backtest validates payment timing only. It does not yet replay historical financing decisions or estimate counterfactual cash balances. The JSON contract and rolling-origin CLI exist. The decision lab accepts simple CSV files (below); source-specific Excel/database adapters, full cash-ledger reconciliation and a production UI are still future work.

## Run the prototype

Requires Python 3.11 or later. From the repository root, ideally inside a fresh virtual environment (`python -m venv .venv`, then activate it), install the project and test dependencies:

    python -m pip install -e ".[test]"

Run the tests, the synthetic demo and the CSV decision lab (defaults to the synthetic files in `examples/`; replace `r.csv` and the other names with your own files):

    pytest -q
    python experiments/run_mvp.py
    python experiments/run_decision_lab.py
    python experiments/run_decision_lab.py --receivables r.csv --obligations o.csv --financing f.csv --settings s.csv --base-policy optimizer --realizations 50

Run the implementation gate (quick smoke run, or the official pre-registered command, about 3 minutes on a laptop):

    python experiments/run_implementation_gate.py --quick
    python experiments/run_implementation_gate.py --portfolio-sizes 100 250 500 1000 --portfolios-per-size 6 --realizations 100 --sensitivity-realizations 30 --sensitivity-shocks 7 15 30 --seed 20261201 --calibration-seed 20261101 --calibration-realizations 50 --risk-quantile-grid 0.5 0.75 0.9 --penalty-rate-grid 1 4 16 --bootstrap-resamples 5000 --write-decision-doc

Gate protocol v2 has a fixed configuration. Configuration flags are rejected; the official run writes `docs/implementation-gate-result-v2.md`:

    python experiments/run_implementation_gate.py --protocol v2 --quick
    python experiments/run_implementation_gate.py --protocol v2 --write-decision-doc

`--quick` only checks that the pipeline runs (two 30-invoice portfolios, five realizations). Its decision line, currently NO-GO, is not a gate result. The official command rewrites `docs/implementation-gate-result.md` (it keeps the run history and analyst notes).

Generated reports go to `reports/` (git-ignored). Legacy benchmark scripts still run:

    python experiments/run_benchmark.py --scenario-count 500 --seed 20260930
    python experiments/run_objective_comparison.py --scenario-count 500 --seed 20260930

Download the IBM Finance Factoring CSV from the [original Kaggle dataset page](https://www.kaggle.com/datasets/hhenry/finance-factoring-ibm-late-payment-histories), check its license/terms, and keep the raw file outside Git. Train the baseline and save a timestamped evaluation report plus model artifact:

    python experiments/train_payment_baseline.py --data path/to/Finance-Factoring-IBM-Late-Payment-Histories.csv

The script uses a chronological split and writes the source file's SHA-256 to the report for traceability. It deliberately excludes `SettledDate`, `DaysToSettle`, `DaysLate`, `Disputed`, `PaperlessDate`, and `PaperlessBill` from predictor features because they are outcomes or their historical availability cannot be established. More details: [Public Invoice Data Experiment](docs/public-invoice-data-experiment.md).

Run a historical timing backtest against an approved JSON extract that follows [Historical Data Contract v1](docs/historical-data-contract.md):

    python experiments/run_historical_backtest.py --data path/to/historical-data.json --origin-start 2025-01-31 --origin-end 2025-12-31 --frequency monthly

The extract must include an owner-approved event-time completeness watermark and timezone-aware event/record timestamps. Use real business dates and appropriate follow-up time. The prototype reports censored cases and receipts recorded after the actual cash date separately. Do not use synthetic fixtures to claim predictive accuracy.

Start the API locally with:

    uvicorn api.main:app --reload

Implemented routes:

| Route | Purpose |
|---|---|
| `GET /health` | Check service status. |
| `GET /generate-demo` | Get a reproducible synthetic demo scenario. |
| `POST /compare` | Submit a structured scenario and compare selected policies. |
| `POST /evidence` | Structured scenario plus `base_policy`: policy results, evidence table, per-invoice counterfactuals, grounded explanations and the optimizer trace. |
| `POST /compare-csv` | The four CSV files as text in a JSON body; same response as `/evidence` plus ingestion warnings. Ingestion errors return HTTP 400 with every row error. |

CSV content is sent as JSON strings (no multipart upload). The `/docs` page is generated API reference, not a product web interface.

## Repository guide

- `api/main.py` — FastAPI application and routes.
- `src/decision_lab/models.py` — domain and simulation result contracts.
- `src/decision_lab/data.py` — synthetic demo and benchmark generators.
- `src/decision_lab/behaviour.py` — payment-timing and risk heuristics.
- `src/decision_lab/policies.py` — reference, baseline and optimizer v2 policies.
- `src/decision_lab/simulator.py` — action cash flows (single source of truth), financing terms and daily cash ledger.
- `src/decision_lab/evaluation.py` — paired realizations and evaluation metrics.
- `src/decision_lab/gate.py` — implementation gate (calibration, criteria, report).
- `src/decision_lab/evidence.py`, `explain.py`, `report.py` — evidence table, counterfactuals, grounded explanations and the shared response builder.
- `src/decision_lab/ingest.py` — CSV ingestion.
- `experiments/run_implementation_gate.py`, `experiments/run_decision_lab.py` — gate and CSV decision-lab CLIs.
- `examples/` — synthetic example CSV inputs.
- `src/decision_lab/historical.py` — timestamp-aware historical data contract.
- `src/decision_lab/rolling_backtest.py` — leakage-aware rolling-origin backtest.
- `experiments/train_payment_baseline.py` — chronological invoice-payment model training.
- `experiments/run_historical_backtest.py` — historical backtest CLI.
- `experiments/run_benchmark.py` — multi-scenario policy benchmark.
- `experiments/run_objective_comparison.py` — cost-aware objective sensitivity.
- `experiments/analyze_benchmark.py` — benchmark failure-case analysis.
- `tests/` — simulator, financing model, policies, evaluation, gate, evidence/explanations, ingestion, API, historical-data and model-training tests.
- `docs/` — architecture, product design, roadmap, calculation validation and data documentation.
- `research/` — problem statement, market scan, and research conclusions.

## Project documentation

- [System architecture and implementation status](docs/architecture.md)
- [Product design and proposed workflow](docs/product-design.md)
- [Project roadmap](docs/project-roadmap.md)
- [Calculation validation and benchmark findings](docs/calculation-validation-report.md)
- [Financing model assumptions](docs/financing-model-assumptions.md)
- [CSV input format](docs/csv-input-format.md)
- [Implementation gate protocol](docs/implementation-gate-protocol.md) and [result](docs/implementation-gate-result.md)
- [Implementation gate protocol v2 (cost-bounded)](docs/implementation-gate-protocol-v2.md) and [result](docs/implementation-gate-result-v2.md)
- [Project quality review (v0.2.0 sign-off)](docs/project-quality-review.md)
- [Historical data contract and rolling backtest](docs/historical-data-contract.md)
- [Public invoice dataset experiment and model metrics](docs/public-invoice-data-experiment.md)
- [Research conclusion](research/final-research-conclusion-2026-09-29.md)
- [Delayed-payment problem statement](research/problem-statement.md)

The original financial-forecast-reliability idea remains part of the project's research history, but it is not the active product direction. The project does not claim commercial novelty or validated performance on real SME portfolios.
