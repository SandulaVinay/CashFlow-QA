# System Architecture — MSME Receivables Decision Lab

## 1. Design principles

1. Deterministic financial calculations come before AI.
2. Every simulation must be reproducible from explicit inputs and a random seed.
3. All policy decisions must be explainable from measurable inputs.
4. No live financing transaction is performed by the prototype.
5. Prediction uncertainty must be visible.
6. Historical/synthetic evaluation is required before making performance claims.
7. The same scenario must be replayable for policy comparison.

## 2. Logical architecture

~~~text
                     Web / API Client
                           |
                           v
                    FastAPI Application
                           |
          +----------------+----------------+
          |                                 |
          v                                 v
   Data Validation                    Simulation API
          |                                 |
          v                                 v
 Canonical Finance Model         Decision / Policy Engine
          |                                 |
          |                    +------------+-------------+
          |                    |            |             |
          v                    v            v             v
 Receivables Behaviour     WAIT       FOLLOW-UP       FINANCE
       Model                                  \\       /      \\
          |                                    \\     /        \\
          +-------------------------------------\\---/---------+
                                                 \\
                                                  v
                                           Cash Simulator
                                                  |
                                                  v
                                         Policy Metrics
                                                  |
                                  +---------------+---------------+
                                  |                               |
                                  v                               v
                          Experiment Runner               Evidence Report
~~~

## 3. Modules (as implemented, v0.2.0)

| Module | Responsibility |
|---|---|
| `decision_lab.models` | Typed Pydantic models: invoices (with optional `history_invoice_count`), obligations, financing offers (per-invoice `max_amount`, optional portfolio `facility_limit`), scenarios (follow-up success probability and cost), actions, daily cash points and metrics. |
| `decision_lab.behaviour` | Payment-timing heuristics: `due_day`, `expected_payment_day`, `quantile_payment_day`, `realized_payment_day` (synthetic draws), `follow_up_succeeds` (stable SHA-256 draw), `payment_delay_risk`. |
| `decision_lab.simulator` | The single source of truth for action cash flows (`action_effect` / `action_cash_flows`), TReDS feasibility, facility-limit validation and the daily cash ledger (`simulate`, with a metrics-only fast path). See `docs/financing-model-assumptions.md`. |
| `decision_lab.policies` | Nine registered policies (`POLICIES`): `wait`, `follow_up_all`, `largest_first`, `earliest_due_first`, `highest_delay_risk_first`, `cash_threshold` (30-day reactive), `follow_up_plus_largest_first`, `optimizer` and `optimizer_finance_only`. Optimizer v2 (`optimize_with_trace`) is a timing-aware, deficit-targeted greedy over all four actions with pruning; it plans on quantile payment days and returns a trace. |
| `decision_lab.engine` | `compare_policies`: decide with each policy and replay all on one common payment realization. |
| `decision_lab.evaluation` | Paired out-of-sample evaluation: `sample_realization` (with unmodeled buyer and portfolio shocks), `evaluate_on_realization` (shortfall, minimum cash, costs, unnecessary financing, liquidity gained), `decision_stability`. |
| `decision_lab.gate` | Implementation gate: held-out calibration, paired main run, sensitivity, bootstrap and the pre-registered GO/NO-GO/INVALID rule (`evaluate_gate_criteria`), markdown rendering. |
| `decision_lab.evidence` | Evidence table (one row per uniform action) and per-invoice counterfactuals against the recommended plan. |
| `decision_lab.explain` | Deterministic, number-grounded explanation templates, the "Insufficient evidence" rule and an optional injected LLM paraphraser that is rejected if it adds ungrounded numbers. No LLM SDK. |
| `decision_lab.ingest` | CSV ingestion for receivables (with leakage-safe history derivation), obligations, financing and settings. See `docs/csv-input-format.md`. |
| `decision_lab.report` | `build_evidence_response`, shared by the CLI and the API. |
| `decision_lab.data` | Synthetic generators: `generate_demo`, `generate_benchmark_case`, `generate_gate_portfolio`. |
| `decision_lab.objective_variants` | Legacy v1 cost-guarded objectives (superseded by `optimize_with_trace`). |
| `decision_lab.historical`, `decision_lab.rolling_backtest` | Historical data contract and rolling-origin payment-timing backtest. |
| `api` | FastAPI routes (section 5). |
| `experiments` | CLIs: `run_implementation_gate.py`, `run_decision_lab.py`, `run_mvp.py`, `run_benchmark.py`, `analyze_benchmark.py`, `run_objective_comparison.py`, `run_historical_backtest.py`, `train_payment_baseline.py`. |

There is no separate `metrics` module; metrics are computed by `simulator.simulate` and `evaluation`.

## 4. Canonical data contracts

### Invoice

invoice_id, buyer_id, invoice_date, due_date, amount, historical_avg_delay_days, historical_delay_std_days, historical_late_rate, eligible_for_treds, history_invoice_count (optional).

### Obligation

date, category, amount.

### FinancingOffer

source (TReDS, OD, OTHER), annual_rate, fee_rate, advance_rate, max_amount, facility_limit (optional).

### Scenario

as_of_date, opening_cash, minimum_cash_buffer, horizon_days, follow_up_acceleration_days, follow_up_success_probability, follow_up_cost_per_invoice, payment_delay_shock_days, seed, financing_offers.

CSV equivalents are documented in `docs/csv-input-format.md`.

## 5. API design (implemented routes)

| Route | Purpose |
|---|---|
| `GET /health` | Service status. |
| `GET /generate-demo` | Reproducible synthetic demo (invoices, obligations, scenario). |
| `POST /compare` | Structured scenario (JSON) and an optional policy list; returns per-policy results with cash curves. |
| `POST /evidence` | Same input plus `base_policy` and `max_counterfactual_invoices`; returns policy results, the planning view, the evidence table, per-invoice counterfactuals, grounded explanations and the optimizer trace. |
| `POST /compare-csv` | The four CSV files as text in a JSON body; returns the `/evidence` response plus `ingestion_warnings`. Ingestion errors return HTTP 400 with the aggregated error list. |

There is no `/simulate` route and no multipart file upload; CSV content is sent as JSON strings.

## 6. Reproducibility

Every experiment receives a dataset version, scenario parameters, policy name, algorithm version, and random seed. The output should include these identifiers.

## 7. Future production architecture

The MVP stays intentionally simple. A later deployment may add React + Tailwind, PostgreSQL, background jobs, object storage, experiment/model artifacts, CI/CD and audit logs.

No component should be introduced before its need is demonstrated.