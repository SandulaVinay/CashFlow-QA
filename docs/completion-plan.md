> Status: FINAL v2 (planner + plan reviewer). Implementation contract for the developer agent.

# Completion Plan: MSME Receivables Decision Lab

- **Branch:** `feat/decision-lab-completion`. It was created from the head of PR #7 (`feat/historical-data-model-training` @ `51dc514`), which stacks on PR #5 and PR #4.
- **Checkout:** a local working copy (machine-specific path removed before commit).
- **Python venv:** a local Python 3.12 virtual environment (path removed). Run `python -m pytest -q` from the repo root.
- **Baseline:** 33 tests pass once `tzdata` is installed. It is already installed in this venv.

## Ground rules for every agent

1. **No git commits, pushes or branch switches.** The user decides later. Leave all changes in the working tree.
2. **Dependencies.** Do not add third-party dependencies other than `tzdata`. No `httpx`, `python-multipart`, numpy, pandas, scipy or LLM SDKs. Use the stdlib (`csv`, `statistics`, `random`, `hashlib`, `math`).
3. **Windows-safe output.**
   - Never print `₹` to stdout. Write "INR", or call `sys.stdout.reconfigure(encoding="utf-8")` at the CLI start.
   - Write files with `encoding="utf-8"`.
   - Read CSV with `encoding="utf-8-sig", newline=""`.
   - Build paths with `pathlib`.
4. **Off-limits files.** Do not modify `src/decision_lab/historical.py`, `src/decision_lab/rolling_backtest.py`, `experiments/train_payment_baseline.py`, `experiments/run_historical_backtest.py`, `tests/test_historical_backtest.py` or `tests/test_payment_training.py`. They belong to PR #7.
5. **Test discipline.** Run `pytest -q` after each work package. Never delete a test to make the suite pass. Replace it only where this plan says so.

---

## Plan review: changes from v1

| # | Change | Why |
|---|---|---|
| R1 | **TReDS residual (A − adv) is released on the due day D, not on the buyer's realized day r.** The TReDS discount runs over D, and TReDS cost and cash timing no longer depend on buyer delay. The gate generator uses TReDS `advance_rate = 1.0`, so there is no residual. | TReDS is factoring without recourse, and the buyer pays the financier/platform on the due date. In v1 the residual still waited for the buyer's late payment, so the MSME still carried buyer-delay risk. |
| R2 | **`simulate` gains `follow_up_success: dict[str,bool] \| bool \| None = None`** to override the stable-hash success draw. Planning views and differential tests pass `True` or the planner's assumption. | v1 had no clean way to make the "planned" simulator path match the optimizer trace. Without this, the trace and simulator could disagree whenever p < 1. |
| R3 | **Keep the `_subset_actions` helper** (trivial, unchanged signature) and `liquidity_cost_optimizer`. | `experiments/analyze_benchmark.py:17-21` imports `_subset_actions`. Deleting it (v1) breaks that script. `tests/test_simulator.py:16` imports `_expected_candidate_score` and `liquidity_cost_optimizer`. |
| R4 | **Error messages stay compatible.** Ineligible invoice: `"Invoice is not eligible for TReDS: {id}"`. Overdue or due today: `"Invoice is not TReDS-feasible (due date must be at least 1 day after as_of_date): {id}"`. | `tests/test_simulator.py:228-243` matches `"not eligible for TReDS"`. |
| R5 | **`compare_policies` keeps passing `payment_days=` as a keyword**, with one shared dict object. | `tests/test_simulator.py:292-318` captures `kwargs["payment_days"]` and asserts identity. |
| R6 | **Gate calibration is joint over (q, λ) and aligned with G1.** Selection rule: lowest cost subject to shortfall non-inferiority on held-out calibration portfolios. | v1 fixed λ = 1.0/yr (₹1 below buffer for 365 days costs ₹1). That makes the optimizer accept small breaches to save cost, while G1 judges shortfall *days*. The objective and the criterion were misaligned, a near-certain G1 failure for avoidable reasons. Calibrating q against its own composite J was also circular. |
| R7 | **Gate size: 24 portfolios (6 per size) × 100 realizations.** Sensitivity uses shocks (7, 15, 30) × 30 realizations. Bootstrap uses 5,000 resamples. | Portfolio-level variance dominates, and paired realizations already remove most within-portfolio noise. More portfolios improve the n = 16 percentile-bootstrap coverage. The spec asks for "100+" scenarios. Estimated runtime is 3–6 minutes (measured: `simulate` with 1,000 invoices is about 4.2 ms with the full curve; `build_realized_payment_days` for 1,000 invoices is about 26 ms). |
| R8 | **Dropped gold-plating:** composite J at several λ values, cost-per-₹-liquidity, and rewriting `objective_variants._score_candidate`. `objective_variants.py` gets only the `treds_feasible` eligibility fix and a "v1 scoring, superseded" docstring note. | Keeps the work feasible in one developer pass. `objective_variants` is a legacy experiment, not part of the definition of done. |
| R9 | **No commits.** "Commit before the official run" is replaced by:<br>(a) the protocol doc is written to disk before the official run;<br>(b) `run_implementation_gate.py --write-decision-doc` refuses to run if `docs/implementation-gate-protocol.md` is missing;<br>(c) the result records the protocol file's SHA-256, `git rev-parse HEAD`, `working_tree_dirty` and the source fingerprint. | Orchestrator constraint (the user decides on commits). |
| R10 | **The evidence and explanation "planning view" uses the recommended plan's planned days.** That is `trace.planned_days` when the base policy is an optimizer, otherwise `expected_payment_day`. The view name is labeled in the output. | Explanations must cite the same numbers the decision was made on. |
| R11 | **Statistical notes added to the protocol:** requiring all comparators is an intersection-union test, so no multiplicity correction is needed; percentile bootstrap with small n tends to under-cover, which G3 and 24 portfolios mitigate. | Makes the protocol defensible. |
| R12 | **Explicit runtime guard.** The gate CLI prints elapsed time per phase. If a `--medium` dry run projects more than 10 minutes, reduce `sensitivity_realizations` to 20 *before* the official run and record this in the protocol. | Laptop constraint. |
| R13 | **CI matrix kept** (ubuntu + windows). `experiments/run_benchmark.py` and `experiments/analyze_benchmark.py` must still run (smoke check with small counts). The stale `optimizer_search` assumption string is updated. | The user works on Windows, and existing scripts must not rot. |

The plan reviewer checked these against the spec (`research/final-research-conclusion-2026-09-29.md`) and found **no missing spec items**:

- four actions (wait, follow-up, TReDS, other financing);
- the evidence table columns, including receivables accelerated;
- five benchmark policies (oldest overdue first = `earliest_due_first`);
- metrics: shortfall days, minimum cash, cost, unnecessary financing, liquidity gained, stability and sensitivity;
- gate: 100–1,000 invoices, 13 weeks, TReDS/OD, 4 baselines + optimizer, 100+ scenarios, stop if no improvement;
- an LLM explains only and says "Insufficient evidence";
- upload of receivables, history, cash requirements and financing assumptions.

---

## 0. Verified gaps (context for the developer)

| # | Gap | Evidence |
|---|---|---|
| 1 | No policy picks FOLLOW_UP or FINANCE_OTHER | `src/decision_lab/policies.py:53-57`, `:91-99` produce only `FINANCE_TREDS` or `WAIT`. The simulator supports all four (`simulator.py:140-179`). |
| 2 | FOLLOW_UP inconsistent | `simulator.py:172-173`: `max(0, base - accel)` can land before the due date. `behaviour.py:67-69`: `max(0, delay - accel)` stops at the due date. |
| 3 | TReDS interest runs over the expected day including delay | `simulator.py:47-49` uses `expected_payment_day` for every source. |
| 4 | `tzdata` not declared | `pyproject.toml` deps are only fastapi, uvicorn and pydantic. `historical.py` and `tests/test_historical_backtest.py` need `Asia/Kolkata`. CI is ubuntu-only. |
| 5 | Per-invoice caps only | `simulator.py:48`. No portfolio facility limit. |
| 6 | Greedy fallback ignores timing | `policies.py:175-193`. |
| 7 | No gate decision | `docs/mvp-experiment.md` never defined the threshold. Earlier benchmarks show the optimizer is not better than the baselines. |
| 8 | No CSV ingestion | `api/main.py` has only `/health`, `/generate-demo` and `/compare`. |
| 9 | No explanation layer | — |
| 10 | README on `main` still describes the old thesis | Resolved when the user merges the stack. Keep this branch's README current. |

**Additional findings:**

- **N1.** `cash_threshold` is identical to `largest_first` (`policies.py:85-88`).
- **N2.** Baselines count `covered += advance` even for invoices arriving before the breach day.
- **N3.** `_expected_gap` starts `min_cash = opening` before day-0 flows, while the simulator takes the minimum over closing balances.
- **N4.** `generate_benchmark_case` creates overdue invoices (`data.py:113`) that are TReDS-eligible.
- **N5.** `httpx` is not installed, so FastAPI `TestClient` is unavailable. Call route functions directly in tests.
- **N6.** `₹` on a cp1252 console raises `UnicodeEncodeError`.

---

## 1. Definition of done

1. **Environment.** `pip install -e ".[test]"` then `pytest -q` passes on Windows and Ubuntu (CI matrix), with `tzdata` declared.
2. **Four-way counterfactual engine** with distinct, documented semantics:
   - **TReDS:** without recourse; discount over the due-day tenor; any residual settled on the due day.
   - **OD/OTHER:** with recourse; repaid at the realized collection; interest over the realized days.
   - **FOLLOW_UP:** never earlier than the due date; probabilistic success; optional cost.
   - Portfolio facility limits apply.
   - One shared `action_cash_flows()` is used by the simulator *and* every planner.
3. **Policies** registered in `POLICIES`:
   - references: `wait`, `follow_up_all`;
   - baselines: `largest_first`, `earliest_due_first`, `highest_delay_risk_first`, `cash_threshold` (now distinct), `follow_up_plus_largest_first`;
   - `optimizer` (v2, timing-aware, multi-action, scales to 1,000 invoices) and `optimizer_finance_only` (ablation).
4. **Evidence table.** Per-action rows (portfolio-uniform action) with financing cost, minimum cash, shortfall days and receivables accelerated, plus per-invoice counterfactual deltas against the recommended plan.
5. **Evaluation metrics** on paired realizations: shortfall days, minimum cash, financing cost, unnecessary financing, liquidity gained, decision stability, and sensitivity to unmodeled delay shocks.
6. **Implementation gate.**
   - The protocol is written to disk before the run.
   - One command runs the gate and writes `docs/implementation-gate-result.md` with GO / NO-GO / INVALID, the protocol SHA-256, the commit SHA and the dirty flag.
   - NO-GO is a valid completed outcome.
7. **Explanation layer.** Deterministic templates, and every number is grounded in engine facts by an enforced check. Says "Insufficient evidence" when history is thin. An optional injected LLM callable is rejected if it introduces ungrounded numbers. No SDK.
8. **CSV ingestion.**
   - Receivables (with history rows), obligations, financing and settings.
   - Leakage-safe history derivation.
   - CLI `experiments/run_decision_lab.py`.
   - API `POST /evidence` and `POST /compare-csv` (CSV text in a JSON body).
   - Example files in `examples/`.
9. **Docs** updated: README, architecture, roadmap, the validation report (new hand calculations), `financing-model-assumptions.md` and `csv-input-format.md`. None claims optimizer superiority unless the gate says GO.

**Out of scope:**

- UI, database, auth, Docker.
- `.xlsx` parsing.
- Live LLM.
- Multi-period re-decisions or deferred financing (all actions are on day 0).
- Partial-invoice financing, buyer-level TReDS limits, pooling.
- ML timing models in policies, real-data validation.
- PR #7 files (see ground rule 4).
- Any git commit or push.

**Priority:** WP0–WP4 are mandatory (they produce the gate decision). WP5–WP7 are required. WP8 is required. If time runs short, finish each WP to its acceptance criteria rather than starting the next one partially.

---

## 2. Work packages (in order)

### WP0: Environment and CI

- **`pyproject.toml`:**
  - add `"tzdata>=2024.1"` to `[project].dependencies`;
  - set `version = "0.2.0"`;
  - keep `[tool.pytest.ini_options] pythonpath = ["src", "."]`.
- **`requirements.txt`:** add `tzdata>=2024.1`. Make the pytest bound match pyproject (`>=8,<10`).
- **`.github/workflows/ci.yml`:**
  - `strategy: { fail-fast: false, matrix: { os: [ubuntu-latest, windows-latest] } }`, `runs-on: ${{ matrix.os }}`;
  - keep the `shell: bash` structure step;
  - add `test -f` lines for `docs/implementation-gate-protocol.md`, `docs/implementation-gate-result.md`, `docs/financing-model-assumptions.md`, `docs/csv-input-format.md`, `examples/receivables.csv` and `experiments/run_implementation_gate.py`.

**Acceptance:** `pytest -q` passes. With `tzdata` declared, `pip install -e .` pulls it in.

---

### WP1: Financing, follow-up and facility model (single source of truth)

**`src/decision_lab/models.py`.** All new fields have defaults, so existing JSON and tests stay valid.

- `Invoice`: `history_invoice_count: int | None = Field(default=None, ge=0)`.
- `FinancingOffer`: `facility_limit: float | None = Field(default=None, gt=0)`. This is the portfolio-wide cap on the total day-0 advances drawn from that source. `max_amount` remains the per-invoice cap.
- `Scenario`: `follow_up_success_probability: float = Field(default=1.0, ge=0, le=1)` and `follow_up_cost_per_invoice: float = Field(default=0.0, ge=0)`.
- `DailyCashPoint`: `financing_repayment: float = 0.0` and `follow_up_cost: float = 0.0`.
- `SimulationMetrics`: `follow_up_cost: float = 0.0` and `outstanding_financing_at_horizon: float = 0.0`.

**`src/decision_lab/behaviour.py`** (add; keep everything existing):

```python
def due_day(invoice: Invoice, scenario: Scenario) -> int:
    return max(0, (invoice.due_date - scenario.as_of_date).days)

def quantile_payment_day(invoice: Invoice, scenario: Scenario, q: float) -> int:
    # Quantile of the zero-inflated clipped-normal delay used by realized_payment_day.
    # p = late_rate; mu = avg; sigma = max(std, 1.0)
    # if p == 0 or q <= 1 - p: delay = 0
    # else: delay = max(0.0, mu + sigma * NormalDist().inv_cdf(min(max((q - (1 - p)) / p, 1e-9), 1 - 1e-9)))
    # return due_day + round(delay) + scenario.payment_delay_shock_days

def follow_up_succeeds(invoice: Invoice, scenario: Scenario) -> bool:
    # u = int.from_bytes(sha256(f"{scenario.seed}:{invoice.invoice_id}:follow-up".encode()).digest()[:8], "big") / 2**64
    # return u < scenario.follow_up_success_probability
```

`realized_payment_day` stays unchanged. Its follow-up rule (delay reduced by accel, floored at 0) is the reference semantics.

**`src/decision_lab/simulator.py`.** The formulas below are the contract.

Notation:

- A = invoice amount
- D = `due_day`
- r = base (WAIT) payment day, realized or planned
- H = `horizon_days`
- adv = min(A·advance_rate, max_amount)
- f = A·fee_rate
- c = `follow_up_cost_per_invoice`

| Action | Cash flows `(day, kind, amount)` | Metrics |
|---|---|---|
| WAIT | `(r, collection, +A)` | cost 0 |
| FOLLOW_UP | `(0, follow_up_cost, c)`. If it succeeds: `(max(D, r − accel), collection, +A)`; otherwise `(r, collection, +A)`. | `follow_up_cost += c`. `accelerated += A` and `follow_up_invoice_count += 1` only if the new day < r. |
| FINANCE_TREDS (without recourse) | `(0, financing_inflow, +adv)`; `(0, financing_cost, disc + f)`; if A − adv > 0: `(D, residual_release, A − adv)`. **No dependency on r.** | `disc = adv·rate·D/365`; interest = disc; fees = f; accelerated += adv; financed += adv; residual_receivable += A − adv. Feasible only if `eligible_for_treds`, D ≥ 1 and a TReDS offer exists. |
| FINANCE_OTHER (OD or OTHER, with recourse) | `(0, financing_inflow, +adv)`; `(0, financing_cost, f)`; `(r, collection, +A)`; `(r, financing_repayment, adv)`; `(r, financing_cost, adv·rate·max(1,r)/365)` | interest = `adv·rate·max(1,r)/365` when r ≤ H. If r > H, the day-r flows fall outside the ledger, interest accrued to H (`adv·rate·H/365`) is counted in metrics only, and `outstanding_financing_at_horizon += adv`. residual_receivable is unchanged (0) for OD. |

- `CashFlow.amount` is always non-negative. The sign comes from the kind.
- Ledger: `closing = opening + collections + residual_release + financing_inflow − obligations − financing_cost − financing_repayment − follow_up_cost`.
- Flows with day > H are dropped from the ledger (never pulled forward).

**Code changes in `simulator.py`:**

- `FinancingTerms` gains `tenor_days: int` and `recourse: bool`.
- `financing_terms(invoice, scenario, source, payment_day: int | None = None) -> FinancingTerms`:
  - TReDS: tenor = `max(1, D)` (ignores `payment_day`), `recourse=False`;
  - OD/OTHER: tenor = `max(1, payment_day if payment_day is not None else expected_payment_day(invoice, scenario))`, `recourse=True`.

  Existing callers with three positional args keep working.
- New:

  ```python
  @dataclass(frozen=True)
  class CashFlow:
      day: int
      kind: Literal["collection","residual_release","financing_inflow","financing_cost","financing_repayment","follow_up_cost"]
      amount: float
  def treds_feasible(invoice, scenario) -> bool          # eligible and due_day >= 1 and a TReDS offer exists
  def treds_infeasible_reason(invoice, scenario) -> str | None   # "not TReDS-eligible" | "due date not in the future" | "no TReDS offer"
  def action_cash_flows(invoice, action: ActionDecision, scenario, payment_day: int, follow_up_success: bool) -> list[CashFlow]
  ```
- `simulate(invoices, obligations, scenario, actions, policy_name, payment_days=None, *, include_cash_curve: bool = True, follow_up_success: dict[str, bool] | bool | None = None)`:
  - Validation (extend the current block):
    - unknown or duplicate ids (existing messages);
    - TReDS on an ineligible invoice → `"Invoice is not eligible for TReDS: {id}"`;
    - TReDS when D < 1 → `"Invoice is not TReDS-feasible (due date must be at least 1 day after as_of_date): {id}"`;
    - source mismatch (existing messages);
    - per-source sum of advances > `facility_limit + 1e-6` → `ValueError(f"Facility limit exceeded for source={source}")`.
  - Follow-up success:
    - `None` → `follow_up_succeeds(invoice, scenario)`;
    - `bool` → applies to all invoices;
    - `dict` → per invoice, defaulting to `follow_up_succeeds`.
  - Build per-day float arrays by aggregating `action_cash_flows`. When `include_cash_curve=False`, return `cash_curve=[]` and compute the metrics from the float arrays. The metrics must be identical either way.
  - Shortfall metrics are over closing balances, as now.
- `src/decision_lab/engine.py`: `compare_policies(..., policy_names=None, payment_days: dict[str,int] | None = None)`. Use `payment_days or build_realized_payment_days(...)` once, and pass it as the keyword `payment_days=` to every `simulate` call (the same object).

**`src/decision_lab/objective_variants.py`** (minimal):

- Change eligibility (around `:219`) to `treds_feasible(invoice, scenario)`.
- Add a module docstring note: "Legacy v1 scoring (pre financing-terms-v2); superseded by policies.optimize_with_trace."

**Tests:**

- **Edit** `tests/test_simulator.py::test_hand_calculated_treds_advance_cost_and_residual_settlement`:
  - interest = `980_000*0.12*30/365` = **9,665.75**;
  - day-0 closing = **1,970,334.25**;
  - residual **20,000 released on day 30** (assert `cash_curve[30].residual_release == 20_000` and `cash_curve[40].residual_release == 0`);
  - ending (H = 45) = **1,990,334.25**;
  - the other metric asserts are unchanged in meaning.
- **New** `tests/test_financing_model.py`:
  - `test_od_hand_calculation`: opening 1,000,000; A = 1,000,000; D = 30; r = 40; H = 45; OD 14%; advance 1.0. Day-0 closing 2,000,000. Day 40: collection +1,000,000, repayment −1,000,000, interest −15,342.47. Ending **1,984,657.53**.
  - `test_treds_cost_and_timing_independent_of_buyer_delay`: r = 35 vs r = 60 gives the same cost and the same cash curve.
  - `test_od_cost_increases_with_delay`.
  - `test_od_after_horizon_reports_outstanding_and_accrued_interest`.
  - `test_follow_up_never_before_due_date`: D = 20, accel 10; r = 25 → day 20; r = 40 → day 30.
  - `test_follow_up_matches_behaviour_reference`: 50 seeded invoices, p = 1. The simulator day equals `realized_payment_day(follow_up=True)` from the same rng state.
  - `test_follow_up_failure_keeps_day_but_charges_cost`: p = 0, cost 1,000.
  - `test_follow_up_success_override`.
  - `test_facility_limit_enforced`: two OD advances of 600k against a 1,000,000 limit raise `ValueError`.
  - `test_overdue_invoice_not_treds_feasible`.
  - `test_metrics_only_path_matches_full_path`.
  - `test_cash_roll_forward_identity`: every point satisfies the ledger.

**Acceptance:** all tests pass, and the hand calculations match to 0.01.

---

### WP2: Policies (four-way, distinct baselines, optimizer v2)

Rewrite `src/decision_lab/policies.py`. Type alias: `PolicyFn = Callable[[list[Invoice], list[Obligation], Scenario], list[ActionDecision]]`. **Policies must never read `scenario.seed`, call `realized_payment_day`, `build_realized_payment_days` or `follow_up_succeeds`.**

**Shared helpers:**

```python
def planned_cash_path(invoices, obligations, scenario, actions: dict[str, ActionDecision],
                      planned_days: dict[str, int], assume_follow_up_success: bool) -> list[float]  # closing balances via action_cash_flows
def _expected_gap(invoices, obligations, scenario, through_day: int | None = None) -> float
    # WAIT plan on expected_payment_day; max(0, buffer - min CLOSING balance over days 0..through_day) (fixes N3)
class FacilityTracker:   # remaining facility per source (None = unlimited); can_draw(source, adv) / draw(source, adv)
def choose_financing(invoice, scenario, tracker) -> ActionDecision | None
    # FINANCE_TREDS if treds_feasible; else FINANCE_OTHER with source "OD" if an OD offer exists and can_draw;
    # else "OTHER" likewise; else None. Draws from the tracker when it returns an action.
def _finance_ranked(invoices, obligations, scenario, ranked, gap: float, base_actions: dict | None = None) -> list[ActionDecision]
    # naive baseline sizing (kept deliberately): finance in rank order, covered += advance, stop when covered >= gap
def _subset_actions(invoices, selected_ids: set[str]) -> list[ActionDecision]   # KEEP (used by experiments/analyze_benchmark.py)
def _expected_candidate_score(invoices, obligations, scenario, selected_ids, expected_payment_days) -> tuple[int, float, int]
    # KEEP signature/return; re-implement on action_cash_flows with TReDS for selected ids
    # (must keep tests/test_simulator.py::test_fast_optimizer_score_matches_full_simulator passing)
```

**Policies:**

| Key | Rule |
|---|---|
| `wait` | All WAIT. |
| `follow_up_all` | FOLLOW_UP every invoice with `expected_payment_day > due_day`, otherwise WAIT. |
| `largest_first` | Gap = `_expected_gap(...)`. Rank by amount descending; finance via `choose_financing`. |
| `earliest_due_first` | Rank by due date ascending. Docstring: "oldest overdue first". |
| `highest_delay_risk_first` | Rank by `payment_delay_risk` descending. |
| `cash_threshold` (**changed**) | Reactive treasurer: acts only on a breach within `CASH_THRESHOLD_LOOKAHEAD_DAYS = 30`. Gap = `_expected_gap(..., through_day=30)`, then largest-first. The docstring says later dips are ignored and that the semantics changed in v0.2.0. |
| `follow_up_plus_largest_first` | Start from `follow_up_all`. Recompute the expected gap with follow-ups applied if `follow_up_success_probability >= 0.5`. Finance largest-first; a financed invoice replaces its follow-up. |
| `optimizer` | `make_optimizer(OptimizerConfig())`. |
| `optimizer_finance_only` | `make_optimizer(OptimizerConfig(use_follow_up=False))`. |

**Optimizer v2:**

```python
@dataclass(frozen=True)
class OptimizerConfig:
    risk_quantile: float = 0.75
    shortfall_penalty_annual_rate: float = 4.0     # λ_day = rate/365 cost per ₹-day below buffer (calibrated in the gate)
    use_follow_up: bool = True
    safety_margin_fraction: float = 0.0

@dataclass(frozen=True)
class OptimizerTrace:
    planned_days: dict[str, int]; planned_closing_cash: list[float]
    planned_shortfall_days: int; planned_shortfall_amount_days: float
    financing_cost: float; follow_up_cost: float; objective_value: float
    unresolved_breach_days: list[int]; iterations: int
    assume_follow_up_success: bool; config: OptimizerConfig

def optimize_with_trace(invoices, obligations, scenario, config=OptimizerConfig()) -> tuple[list[ActionDecision], OptimizerTrace]
def make_optimizer(config: OptimizerConfig) -> PolicyFn
def liquidity_cost_optimizer(invoices, obligations, scenario) -> list[ActionDecision]   # KEEP name; = make_optimizer(OptimizerConfig())
```

The algorithm uses planned data only:

1. Set `planned_days[i] = quantile_payment_day(i, scenario, q)` and `assume_follow_up_success = (p >= q)`, where p = `follow_up_success_probability`. This is a consistent risk posture. Let λ = `shortfall_penalty_annual_rate / 365`.
2. **Follow-up pass** (if `use_follow_up` and `assume_follow_up_success`). FOLLOW_UP invoice i if `planned_days[i] > due_day(i)` and `c <= A · min(accel, planned_days[i] − due_day) · λ`.

   If `assume_follow_up_success` is False, no follow-ups are planned. Document this: a follow-up with no assumed success has no planned benefit.
3. **Deficit-targeted greedy.** Let `B* = buffer·(1 + safety_margin_fraction)` and `P` = the planned closing path. Then loop:
   1. Find the first `t* >= cursor` with `P[t*] < B*`. If there is none, stop.
   2. Set `need = B* − P[t*]`.
   3. Build the candidates: for each non-financed invoice and each feasible source (TReDS if feasible; OD or OTHER if the facility allows), compute `delta(i, s)` = Σ new-action flows with day ≤ t* − Σ current-action flows with day ≤ t*. This is O(1), since an invoice has at most 5 flows. Keep only `delta > 0`; this excludes invoices that arrive before t* (fixes N2).
   4. Choose: if any candidate has `delta >= need`, pick the lowest absolute cost. Otherwise pick the lowest `cost/delta`.
   5. Accept only if `cost <= λ · (reduction in planned shortfall amount-days)`. Compute the reduction in O(H) for the chosen candidate only.
   6. On acceptance, apply it, update P in O(H), draw on the facility and repeat at the same t*.
   7. On rejection, or when there is no candidate, append t* to `unresolved_breach_days` and set `cursor = t* + 1`.
4. **Pruning (unnecessary financing).** Visit financed invoices in descending cost. Revert one to its pre-financing action if planned `J = financing_cost + follow_up_cost + λ·shortfall_amount_days` does not increase.
5. Return the actions in invoice order plus the trace.

Target: under 2 s for 1,000 invoices on this laptop. Use plain floats and lists in the inner loops, not pydantic.

**Registry.** Keep the existing keys and add the new ones. Order:

```python
POLICIES = {"wait", "follow_up_all", "largest_first", "earliest_due_first", "highest_delay_risk_first",
            "cash_threshold", "follow_up_plus_largest_first", "optimizer", "optimizer_finance_only"}
```

**Tests:**

- **Edit** `test_simulator.py::test_optimizer_returns_only_valid_actions`: the allowed set is all four actions.
- **Replace** `test_simulator.py::test_optimizer_scores_using_expected_payment_timing` with tests in `tests/test_policies.py`:
  - `test_policies_invariant_to_realization_seed`: every policy returns identical actions when only `scenario.seed` changes.
  - `test_optimizer_plans_with_quantile_days`.
  - `test_optimizer_never_calls_realization`: monkeypatch `decision_lab.behaviour.realized_payment_day`, `decision_lab.simulator.build_realized_payment_days` and `decision_lab.behaviour.follow_up_succeeds` (and any names imported into `policies`) to raise.
- New in `tests/test_policies.py`:
  - `test_cash_threshold_differs_from_largest_first`: a breach only at day 60 leaves `cash_threshold` all WAIT, while `largest_first` finances.
  - `test_baselines_use_od_when_treds_infeasible`.
  - `test_all_policies_respect_facility_limits`: `simulate` does not raise across 20 `generate_gate_portfolio` seeds at size 60.
  - `test_optimizer_does_not_finance_invoice_arriving_before_breach`.
  - `test_optimizer_trace_matches_simulator`: `simulate(actions, payment_days=trace.planned_days, follow_up_success=trace.assume_follow_up_success)` closing balances equal `trace.planned_closing_cash`.
  - `test_optimizer_scales_to_1000_invoices`: completes with valid actions; no strict timing assertion.
  - `test_follow_up_all_only_late_invoices`.
- Keep `test_fast_optimizer_score_matches_full_simulator` and `test_benchmark_case_generation_is_reproducible` passing.

---

### WP3: Evaluation module

New file `src/decision_lab/evaluation.py`:

```python
def realization_seed(base: int, portfolio_index: int, r: int) -> int   # base*1_000_003 + portfolio_index*10_007 + r  (never Python hash())
def sample_realization(invoices, scenario, realization_seed: int, buyer_shock_probability: float = 0.0,
                       buyer_shock_days: tuple[int, int] = (7, 30), extra_shock_days: int = 0) -> tuple[Scenario, dict[str, int]]
    # realized = scenario.model_copy(update={"seed": realization_seed})
    # days = build_realized_payment_days(invoices, realized)
    # rng = random.Random(realization_seed * 7919 + 17)
    # for buyer in sorted({i.buyer_id for i in invoices}): if rng.random() < p: shock[buyer] = rng.randint(*buyer_shock_days)
    # days[i] += shock.get(i.buyer_id, 0) + extra_shock_days        # unmodeled by policies
    # returns (realized, days); follow-up success in simulate comes from realized.seed

class PairedOutcome(BaseModel):
    policy: str; shortfall_days: int; shortfall_amount_days: float; minimum_cash: float
    financing_cost: float; follow_up_cost: float; total_action_cost: float
    financed_amount: float; accelerated: float
    unnecessary_financing_amount: float  # max(0, financed_amount − max(0, buffer − min_cash_WAIT))
    unnecessary_financing_cost: float    # financing_cost × unnecessary_amount / financed_amount (0 if financed_amount == 0)
    liquidity_gained: float              # min_cash_policy − min_cash_WAIT (same realization)

def evaluate_on_realization(invoices, obligations, realized_scenario, payment_days, actions_by_policy: dict[str, list[ActionDecision]]) -> dict[str, PairedOutcome]
    # always simulates WAIT internally as the reference (include_cash_curve=False)
def decision_stability(policy_fn, invoices, obligations, scenario, base_actions=None) -> float
    # mean Jaccard of non-WAIT {(invoice_id, action, financing_source)} between base decision and decisions under
    # (a) payment_delay_shock_days + 3, (b) opening_cash × 0.95; Jaccard of two empty sets = 1.0
```

**Tests** (`tests/test_evaluation.py`):

- A hand-computed toy case for unnecessary financing and liquidity gained.
- `sample_realization` is deterministic and shocks only the selected buyers.
- `wait` stability is 1.0.

---

### WP4: Implementation gate experiment

**Files:**

- `src/decision_lab/data.py`: add `generate_gate_portfolio(seed: int, invoice_count: int) -> tuple[list[Invoice], list[Obligation], Scenario]`. Do not touch `generate_demo` or `generate_benchmark_case`.
- `src/decision_lab/gate.py` (library).
- `experiments/run_implementation_gate.py` (CLI).
- `docs/implementation-gate-protocol.md`: written to disk **before** the official run.
- `docs/implementation-gate-result.md`: written by the CLI.

**Portfolio generator.** Use `rng = random.Random(seed)`, as_of 2026-10-01, `horizon_days = 91` (13 weeks).

- **Buyers:** `n = max(8, invoice_count // 12)`. Each buyer gets:
  - `late_rate ~ U(0.1, 0.9)`
  - `avg_delay ~ U(5, 45)`
  - `std ~ U(3, 20)`
  - `on_treds = rng.random() < 0.6`
  - `history_invoice_count = rng.choice([0, 2, 4, 8, 15, 30, 60])`

  Buyer choice uses weights `1/(k+1)` (concentration).
- **Invoices:**
  - `amount = round(clip(rng.lognormvariate(log(300_000), 0.8), 25_000, 5_000_000), -3)`
  - `due = as_of + randint(-15, 75)`
  - `invoice_date = due − choice([30, 45, 60, 90])`
  - `eligible_for_treds = on_treds`
  - history fields from the buyer.
- **Totals:** R = Σ amounts. Obligation load `L = U(0.85, 1.15)·R`, split:
  - payroll 30% on days 7, 37, 67;
  - suppliers 45% weekly on days 3, 10, …, 87 (13 dates), each weight × U(0.7, 1.3), renormalized to 45%;
  - tax 15% on days 20, 50, 80;
  - EMI/rent 10% on days 5, 35, 65.
- **Cash:** `opening_cash = U(0.05, 0.20)·R`; `minimum_cash_buffer = U(0.04, 0.10)·R`.
- **Offers:**
  - TReDS: `annual_rate U(0.08, 0.14)`, fee 0, **advance_rate 1.0**, max_amount 5e6, no facility limit.
  - OD: `annual_rate U(0.11, 0.18)`, fee 0, advance U(0.75, 0.90), max_amount 5e6, `facility_limit = U(0.15, 0.35)·R`.
  - Fees are 0, consistent with `experiments/run_benchmark.py`.
- **Follow-up:** `follow_up_acceleration_days` from {3, 7, 10, 14}, `follow_up_success_probability ~ U(0.3, 0.7)`, `follow_up_cost_per_invoice = 1_000`.
- **Known shock:** `payment_delay_shock_days = 0`. Scenario seed = `seed`.

**Library API (`gate.py`):**

```python
GATE_COMPARATORS = ("largest_first", "earliest_due_first", "highest_delay_risk_first", "cash_threshold", "follow_up_plus_largest_first")
GATE_POLICIES = ("wait", "follow_up_all", *GATE_COMPARATORS, "optimizer", "optimizer_finance_only")

@dataclass(frozen=True)
class GateConfig:
    portfolio_sizes: tuple[int, ...] = (100, 250, 500, 1000)
    portfolios_per_size: int = 6                 # 24 portfolios
    realizations: int = 100
    sensitivity_realizations: int = 30
    sensitivity_shocks: tuple[int, ...] = (7, 15, 30)   # shock 0 = first sensitivity_realizations of the main run without buyer shocks
    seed: int = 20261201
    calibration_seed: int = 20261101
    calibration_realizations: int = 50
    risk_quantile_grid: tuple[float, ...] = (0.5, 0.75, 0.9)
    penalty_rate_grid: tuple[float, ...] = (1.0, 4.0, 16.0)
    buyer_shock_probability: float = 0.10
    buyer_shock_days: tuple[int, int] = (7, 30)
    bootstrap_resamples: int = 5_000

def calibrate_optimizer(config) -> tuple[OptimizerConfig, dict]
def run_gate(config) -> GateResult            # pydantic: metadata, calibration, per-policy summaries, per-portfolio diffs, sensitivity, decision
def evaluate_gate_criteria(per_portfolio_diffs: dict[str, list[tuple[float, float]]], comparator_cost_totals: dict[str, tuple[float, float]],
                           wait_shortfall_rate: float, resamples: int, seed: int) -> GateDecision   # pure function
def render_gate_markdown(result) -> str
```

**Procedure:**

1. **Calibration (held out).**
   - Use 4 calibration portfolios: seed `calibration_seed + k`, one per size.
   - Use `calibration_realizations` paired realizations with the buyer shock enabled.
   - For each (q, rate) in the grid, compute the optimizer's mean shortfall days and mean total action cost. Compute the same for each comparator.
   - **Selection rule:** among configs with `mean_SF_opt <= min_K mean_SF_K + 0.25`, choose the lowest mean total action cost. If none qualify, choose the lowest mean SF. Ties go to lower cost, then smaller q, then smaller rate.
   - The chosen config is used for both `optimizer` and `optimizer_finance_only` (with `use_follow_up=False`). Record the full grid.
2. **Gate run.**
   - Portfolios p = 0..23: seed `config.seed + p`, size `portfolio_sizes[p % len(sizes)]`.
   - Decide each policy once on the nominal scenario (record optimizer runtime by size).
   - For r in range(realizations): `sample_realization(..., realization_seed(config.seed, p, r), buyer_shock_probability, buyer_shock_days)`, then `evaluate_on_realization` with metrics only.
   - Compute decision stability per (portfolio, policy).
3. **Sensitivity** (reported, not a criterion). For each shock in `sensitivity_shocks`, use the first `sensitivity_realizations` seeds with `extra_shock_days=shock`, buyer shocks off, and decisions unchanged. Report the 0-shock reference the same way. Report per policy and shock: mean shortfall days, share of pairs with any shortfall, and mean minimum cash.

**Pre-registered criteria.** Copy these verbatim into the protocol doc.

- **Unit:** (portfolio, realization) pairs, paired across policies.
- **Per comparator K and portfolio p:**
  - `dSF_p = mean_r(SF_opt − SF_K)` (shortfall days);
  - `dC_p = mean_r(Cost_opt − Cost_K)`, with Cost = financing + follow-up.
- **95% CI:** percentile bootstrap over the 24 per-portfolio means; `bootstrap_resamples` resamples with `random.Random(config.seed)`.

| Check | Condition (must hold for **every** K in `GATE_COMPARATORS`) |
|---|---|
| **V0 validity** | WAIT has ≥ 1 shortfall day in ≥ 50% of all main-run pairs. Otherwise the result is **INVALID** and no GO/NO-GO is issued. |
| **G1 liquidity non-inferiority** | mean_p dSF_p ≤ 0.5 days **and** the CI upper bound is ≤ 1.0 day. |
| **G2 measurable improvement** | (a) mean_p dSF_p ≤ −1.0 day with CI upper bound < 0, **or** (b) ΣCost_opt / ΣCost_K − 1 ≤ −10% with the CI upper bound of mean_p dC_p < 0. Option (b) is unavailable when ΣCost_K = 0. |
| **G3 consistency** | In ≥ 75% of portfolios: dSF_p ≤ 0.5 **and** (dC_p ≤ 0 **or** dSF_p ≤ −1). |

- **GO** = V0 ∧ (G1 ∧ G2 ∧ G3 for all five comparators). Otherwise **NO-GO**.
- **Statistical notes** (put these in the protocol):
  - Requiring every comparator is an intersection-union test, so no multiplicity correction is needed.
  - The percentile bootstrap with 24 clusters can under-cover; G3 is the robustness guard.
  - The realizations come from the same distribution family as the planning model. Unmodeled buyer shocks and the extra-shock sensitivity are the mitigations, and this is a stated limitation.
- **Ablation.** `optimizer_finance_only` is reported with the same statistics. The result doc must state whether a GO depends on follow-up.
- **Under NO-GO**, the result doc states that application build-out beyond the research prototype stops, and that further objective or model changes require a new protocol version. Under INVALID, the doc says so and which V0 number failed.

**Reported metrics per policy:**

- mean/p50/p90 shortfall days and the share of pairs with any shortfall;
- mean shortfall amount-days and mean minimum cash;
- mean financing cost, mean follow-up cost and mean total action cost;
- mean unnecessary financing (amount and cost) and mean liquidity gained;
- mean decision stability;
- the sensitivity table;
- optimizer runtime by size.

**CLI** `experiments/run_implementation_gate.py`:

- Flags mirror `GateConfig`: `--portfolio-sizes`, `--portfolios-per-size`, `--realizations`, `--sensitivity-realizations`, `--sensitivity-shocks`, `--seed`, `--calibration-seed`, `--calibration-realizations`, `--risk-quantile-grid`, `--penalty-rate-grid`, `--bootstrap-resamples`.
- Plus `--quick`, `--out-dir` (default `reports/implementation-gate`) and `--write-decision-doc`.
- `--quick`: sizes (30,), 2 portfolios per size, 5 realizations, 5 sensitivity realizations, shocks (15,), grid q (0.75,) × rate (4.0,), 5 calibration realizations and 200 resamples. It never writes the decision doc.
- **Outputs:** `<out-dir>/<experiment_id>/summary.json`, `report.md` and `pairs.csv`. Metadata:
  - `git rev-parse HEAD` and `working_tree_dirty` (from `git status --porcelain`; tolerate git missing);
  - source SHA-256 (reuse or copy `source_fingerprint` from `experiments/run_benchmark.py`);
  - **protocol file SHA-256**;
  - `policy_version="decision-lab-v3"`, `model_version="payment-timing-v2+financing-terms-v2"`;
  - the full config, the calibrated config, and elapsed seconds per phase.
- `--write-decision-doc`:
  - aborts with a clear message if `docs/implementation-gate-protocol.md` does not exist;
  - otherwise (over)writes `docs/implementation-gate-result.md` with: the decision, which criteria failed for which comparator (with numbers), the summary tables, the calibration table, the ablation, the sensitivity, the metadata (including protocol SHA-256 and dirty flag), and the limitations. The limitations must include: same-family synthetic realizations; static day-0 decisions; no real data; no commits at run time.
- The CLI prints progress and elapsed time per phase (ASCII only).

**Official command** (run once, after `pytest` passes and the protocol doc exists):

```
python experiments/run_implementation_gate.py --portfolio-sizes 100 250 500 1000 --portfolios-per-size 6 --realizations 100 --sensitivity-realizations 30 --sensitivity-shocks 7 15 30 --seed 20261201 --calibration-seed 20261101 --calibration-realizations 50 --risk-quantile-grid 0.5 0.75 0.9 --penalty-rate-grid 1 4 16 --bootstrap-resamples 5000 --write-decision-doc
```

**Runtime guard.**

- Before the official run, time a medium run on `--portfolio-sizes 100 1000 --portfolios-per-size 1 --realizations 20`, and project the full runtime.
- If the projection exceeds 10 minutes, reduce `--sensitivity-realizations` to 20 and then `--calibration-realizations` to 30. Record the final parameters in the protocol **before** the official run.
- Run the official command in the background if the tooling requires it.

**Integrity rules:**

- No tuning after seeing official gate results. The generator's validity parameters may be adjusted only by looking at **calibration seeds** (to satisfy V0), before the official run.
- If a bug is found after the official run, fix it, note it in the result doc's "Run history" section, and re-run the same protocol.

**Tests (`tests/test_gate.py`):**

- `evaluate_gate_criteria` on synthetic arrays: GO; NO-GO for each failing G1, G2 and G3; INVALID for V0; option (b) unavailable when comparator cost is 0.
- `run_gate(quick config)` twice gives an identical decision and per-policy summaries (ignore timestamps and ids).
- `generate_gate_portfolio` is reproducible, honors the invoice count, sets the OD facility limit, and sets TReDS advance 1.0.
- The rendered markdown contains "Decision:" and every comparator name.
- Keep test runtime small (quick configs only).

---

### WP5: Evidence table and per-invoice counterfactuals

New file `src/decision_lab/evidence.py`:

```python
class ActionEvidenceRow(BaseModel):
    action: ActionType; label: str      # "Wait", "Follow-up", "TReDS", "OD"
    applied_invoice_count: int; skipped_invoice_count: int; skipped_reasons: dict[str, int]
    financing_cost: float; follow_up_cost: float; minimum_cash: float
    cash_shortfall_days: int; cash_shortfall_amount_days: float
    receivables_accelerated: float; financed_amount: float

def action_evidence_table(invoices, obligations, scenario, payment_days: dict[str, int] | None = None,
                          follow_up_success: bool = True) -> list[ActionEvidenceRow]
    # payment_days default = expected_payment_day schedule. Rows in order WAIT, FOLLOW_UP, FINANCE_TREDS, FINANCE_OTHER(OD).
    # Uniform action applied to every feasible invoice; infeasible → WAIT with reason.
    # OD row: fill by due date ascending until facility exhausted ("OD facility exhausted").

class InvoiceActionOutcome(BaseModel):
    action: ActionType; financing_source: str | None; feasible: bool; infeasible_reason: str | None
    financing_cost: float; follow_up_cost: float; minimum_cash: float; cash_shortfall_days: int
    delta_minimum_cash: float; delta_shortfall_days: int; delta_total_cost: float   # vs base plan

class InvoiceCounterfactualSet(BaseModel):
    invoice_id: str; recommended_action: ActionType; recommended_source: str | None; outcomes: list[InvoiceActionOutcome]

def invoice_counterfactuals(invoices, obligations, scenario, base_actions, payment_days=None, follow_up_success: bool = True,
                            invoice_ids: list[str] | None = None, max_invoices: int = 10) -> list[InvoiceCounterfactualSet]
    # default ids: non-WAIT invoices in base plan, then largest by amount, capped at max_invoices. Metrics-only simulations.
```

**Planning view (R10).** Callers pass `trace.planned_days` and `trace.assume_follow_up_success` when the recommended plan comes from an optimizer, and otherwise expected days with `follow_up_success=True`. The response labels the view (`"planning_view": "optimizer_quantile_q=0.75"` or `"expected"`).

**Tests** (`tests/test_evidence_explain.py`):

- On `generate_demo(42)`: there are four rows in order, and WAIT cost is 0.
- The TReDS row skips `INV-006` with the reason "not TReDS-eligible".
- The OD row's `receivables_accelerated` equals the sum of its OD advances.
- Hand case: switching one invoice from WAIT to TReDS gives `delta_total_cost` equal to the discount, and a `delta_minimum_cash` that matches a direct `simulate`.
- An exhausted OD facility is flagged as infeasible.

---

### WP6: Explanation layer

New file `src/decision_lab/explain.py`:

```python
MIN_HISTORY_INVOICES = 5
class EvidenceSufficiency(BaseModel): status: Literal["sufficient", "insufficient"]; reasons: list[str]; history_invoice_count: int | None
def assess_evidence(invoice, min_history=MIN_HISTORY_INVOICES) -> EvidenceSufficiency   # None or < min → insufficient
class Explanation(BaseModel):
    subject: str; text: str; facts: dict[str, float | int | str]; sufficiency: EvidenceSufficiency | None = None
    source: Literal["template", "llm"] = "template"; llm_rejected: bool = False
def fmt_inr(x: float) -> str          # f"₹{x:,.0f}" — files/API only; never printed to the Windows console
def explain_invoice_action(cf: InvoiceCounterfactualSet, invoice, scenario, planned_day: int) -> Explanation
def explain_policy_comparison(results: list[SimulationResult], invoices, scenario) -> Explanation
def numbers_in_text(text: str) -> list[float]   # regex r"(?<![\w-])-?\d[\d,]*(?:\.\d+)?(?![\w-])"; strip ',' (handles Indian grouping); ignores ids like INV-006 and ISO dates
def verify_grounded(text: str, facts: dict) -> list[str]   # numeric tokens not equal (abs tol 0.5) to any numeric fact
LLMCallable = Callable[[str], str]
def explain_with_llm(base: Explanation, llm: LLMCallable) -> Explanation
    # prompt = facts JSON + base text + "Use only these numbers." If verify_grounded(output) non-empty or llm raises →
    # return base with llm_rejected=True; else source="llm".
```

**Templates:**

- Every number comes from `facts`, formatted by one formatter.
- Do not put dates or percentages in the text unless the exact rendered number is also in `facts` (for example store `annual_rate_pct = 12.0`).
- Invoice example: "{label} selected for {invoice_id}. Planned payment day {d} (due day {due}). Waiting leaves {wait_sf} days below the buffer with minimum cash {x}. This action leaves {sf} days and minimum cash {y} at a cost of {c}."
- When evidence is insufficient, the text **starts with** "Insufficient evidence:" and names the history count and the minimum (both in `facts`).
- The policy comparison is prefixed with "Insufficient evidence:" when more than 50% of receivable value has insufficient history.

**Tests:**

- Every numeric token in every template explanation (demo and one gate portfolio) is grounded.
- `history_invoice_count=2` produces text starting with "Insufficient evidence".
- A fake LLM that returns an invented "₹99,999" is rejected.
- A paraphrase with the same numbers is accepted.
- Facts equal the engine values exactly.

---

### WP7: CSV ingestion, CLI and API

New file `src/decision_lab/ingest.py` (stdlib `csv`; text is parsed from strings; the file loader reads with `encoding="utf-8-sig", newline=""`; strip a leading BOM from text too):

```python
class IngestionError(ValueError):
    def __init__(self, errors: list[str]): ...   # e.g. "receivables.csv row 7: due_date '31/12/2026' is not ISO YYYY-MM-DD"
@dataclass(frozen=True)
class BuyerHistory: late_rate: float; avg_delay_days: float; std_delay_days: float; invoice_count: int
def parse_settings_csv(text: str) -> dict    # key,value rows; required: as_of_date, opening_cash, minimum_cash_buffer;
                                             # optional: horizon_days=91, follow_up_acceleration_days=10, follow_up_success_probability=1.0,
                                             # follow_up_cost_per_invoice=0, payment_delay_shock_days=0, seed=42
def parse_financing_csv(text: str) -> list[FinancingOffer]   # source,annual_rate,fee_rate,advance_rate,max_amount[,facility_limit]
def parse_obligations_csv(text: str) -> list[Obligation]     # date,category,amount
def derive_buyer_history(rows: list[dict], as_of_date: date) -> dict[str, BuyerHistory]
def parse_receivables_csv(text: str, as_of_date: date) -> tuple[list[Invoice], list[str]]   # (open invoices, warnings)
    # columns: invoice_id,buyer_id,invoice_date,due_date,amount[,eligible_for_treds][,actual_payment_date]
    #          [,historical_avg_delay_days,historical_delay_std_days,historical_late_rate,history_invoice_count]
def load_case_from_csv_texts(receivables, obligations, financing, settings) -> tuple[list[Invoice], list[Obligation], Scenario, list[str]]
def load_case_from_files(receivables_path, obligations_path, financing_path, settings_path) -> tuple[...]
```

**Rules:**

- **History vs open rows:**
  - A row is **history** if `actual_payment_date` is set **and** ≤ `as_of_date`.
  - A row is **open** if `invoice_date ≤ as_of_date` and the payment is blank or > `as_of_date`. For a payment > `as_of_date`, add a warning ("payment date after as_of_date ignored to prevent leakage").
  - Rows with `invoice_date > as_of_date` are skipped with a warning.
- **Buyer history** (history rows only):
  - delay = `max(0, (paid − due).days)`
  - `late_rate` = share of rows with delay > 0
  - `avg` = mean of delay over late rows (the conditional mean, matching `realized_payment_day`)
  - `std` = `pstdev` over late rows (0 if fewer than 2)
  - count = n
- **Overrides and fallbacks:**
  - Explicit history columns on an open row override the derived values.
  - Buyers with no history get pooled history across all buyers and `history_invoice_count = 0`. If there is no history at all, use late_rate 0.5, avg 15, std 10, count 0, and add a warning.
- **Field parsing:**
  - Amounts strip `₹`, `,` and spaces; `"1,00,000"` → 100000.
  - Booleans accept true/false/yes/no/1/0 (default true).
  - Dates must be ISO `YYYY-MM-DD`.
  - `due_date < invoice_date` is an error.
  - Missing required columns are an error.
  - Collect all row errors (with file name and 1-based data row number) before raising.

**Shared response builder** (put it in `src/decision_lab/report.py` so the CLI and API share it):

```python
def build_evidence_response(invoices, obligations, scenario, policy_names: list[str] | None, base_policy: str,
                            max_counterfactual_invoices: int = 10) -> dict
    # results: per policy {policy, metrics, actions} via compare_policies (no cash curves in output),
    # planning_view, action_evidence_table, invoice_counterfactuals, explanations (invoice + comparison),
    # optimizer_trace (dict, if base_policy is an optimizer), disclaimer (synthetic/research-prototype text)
```

**CLI** `experiments/run_decision_lab.py`:

- Arguments: `--receivables --obligations --financing --settings [--policies ...] [--base-policy optimizer] [--realizations 50] [--out-dir reports/decision-lab]`.
- Prints ASCII tables in INR (policy table and evidence table).
- Writes `response.json` and `report.md` (UTF-8, with explanations) plus a Monte Carlo summary over `--realizations` using `evaluation.sample_realization` and `evaluate_on_realization` (mean shortfall days, share with shortfall, mean cost per policy).
- Defaults to the `examples/` files when no paths are given.

**Example data** in `examples/` (all synthetic, with a header comment in the docs and not in the CSVs):

- `receivables.csv`: about 30 rows across 6 buyers. Include settled history rows. One buyer has no history; one invoice is TReDS-ineligible; one invoice is overdue.
- `obligations.csv` (13 weeks).
- `financing.csv`: TReDS, plus OD with a `facility_limit`.
- `settings.csv`.

**API** (`api/main.py`):

- Keep `/health`, `/generate-demo` and `/compare` unchanged in shape.
- Add:
  ```python
  class EvidenceRequest(CompareRequest): base_policy: str = "optimizer"; max_counterfactual_invoices: int = Field(10, ge=0, le=200)
  @app.post("/evidence")     -> build_evidence_response(...)
  class CsvCompareRequest(BaseModel): receivables_csv: str; obligations_csv: str; financing_csv: str; settings_csv: str
                                     policies: list[str] = []; base_policy: str = "optimizer"; max_counterfactual_invoices: int = 10
  @app.post("/compare-csv")  -> build_evidence_response(...) + {"ingestion_warnings": [...]}
  ```
- `IngestionError` → `HTTPException(400, detail=errors)`. An unknown policy or base policy → `HTTPException(400)`.
- App version `0.2.0`.

**Tests:**

- `tests/test_ingest.py`:
  - the example files load;
  - derived history matches a hand calculation for one buyer;
  - a payment after `as_of` is excluded from history and the invoice stays open;
  - errors are aggregated with row numbers;
  - a BOM-prefixed CSV parses;
  - `"1,00,000"` → 100000.
- `tests/test_api.py` calls `api.main` route functions **directly** (no httpx):
  - the example CSV gives the expected keys;
  - a bad CSV raises `HTTPException` with status 400;
  - an unknown policy raises 400.

---

### WP8: Documentation and artifacts refresh

- **New** `docs/financing-model-assumptions.md`:
  - the WP1 formulas table;
  - TReDS (without recourse, due-day tenor, residual on the due day) vs OD/OTHER (with recourse, realized tenor);
  - facility and follow-up semantics;
  - fees = 0 in benchmarks;
  - the post-horizon OD treatment.

  Cite the RBI TReDS FAQ URL already in `research/final-research-conclusion-2026-09-29.md`. State that these are modeling assumptions, not contract terms.
- **New** `docs/implementation-gate-protocol.md` (written before the official run): the WP4 config, seeds, procedure, criteria verbatim, statistical notes, integrity rules and runtime adjustments.
- **New** `docs/csv-input-format.md`: columns, types, required/optional fields, the leakage rule, history derivation, and an example using `examples/`.
- **Update** `docs/calculation-validation-report.md`:
  - replace the financing hand calculation (TReDS: 30-day tenor, residual on day 30, the numbers from WP1);
  - add the OD and follow-up hand calculations;
  - update "Remaining research limits" (follow-up and OD are now benchmarked; facility limits exist; there is no exact-search limit);
  - regenerate the seed-42 table with `python experiments/run_mvp.py` (update `run_mvp.py` if needed so all policies print, ASCII-safe);
  - mark old benchmark numbers "superseded by financing-terms-v2".
- **Update** `docs/architecture.md`: the module list (evaluation, evidence, explain, ingest, gate, report) and the actual API routes. Remove claims of non-existent modules or CSV loading that predates this work.
- **Update** `docs/project-roadmap.md` (gate status links to the result doc; CSV upload done; UI out of scope; template explanations done) and the `docs/mvp-experiment.md` success gate (link the protocol).
- **Update** `README.md`:
  - the feature list (four actions, nine policies, evidence table, grounded explanations, CSV);
  - run commands (tests, the gate in quick and official modes, `run_decision_lab.py`, uvicorn);
  - the routes table (remove "The API does not accept file uploads");
  - a one-paragraph gate result that states GO, NO-GO or INVALID honestly and links the result doc.
- **Update** `experiments/run_benchmark.py`:
  - the policy list from `POLICIES`;
  - remove the stale `"optimizer_search"` assumption and the exact-search counters;
  - set `policy_version="decision-lab-v3"`.

  Smoke-run `run_benchmark.py --scenario-count 3` and `analyze_benchmark.py` (if it has a small mode); `analyze_benchmark.py` must at least import.
- Delete any generated `reports/` output before handing over. Reports are not tracked; add `/reports/` to `.gitignore`.

---

## 3. Sequencing

```
WP0 → WP1 → WP2 → WP3 → WP4 (protocol doc → quick run → medium timing → official run → result doc)
                    └→ WP5 → WP6 → WP7  (independent of the gate outcome; may be done before the official gate run)
WP8 last (needs the gate result and regenerated MVP numbers)
```

Run `pytest -q` after every WP. Do not commit.

---

## 4. Risks and breakages

**Deliberate test edits (only these):**

- `test_hand_calculated_treds_advance_cost_and_residual_settlement`: new formula.
- `test_optimizer_returns_only_valid_actions`: wider action set.
- `test_optimizer_scores_using_expected_payment_timing`: replaced by stronger no-hindsight tests (do not just delete it).

**Must keep passing unchanged:**

- `test_fast_optimizer_score_matches_full_simulator` (keep the `_expected_candidate_score` contract);
- `test_benchmark_case_generation_is_reproducible`;
- `test_policy_comparison_passes_one_common_payment_realization` (keyword `payment_days=`, shared object);
- `test_ineligible_invoice_cannot_be_financed_through_treds` (message);
- `test_invalid_action_references_are_rejected` (messages).

**Other risks:**

- **Result discontinuity.** All prior benchmark numbers change. Bump the version strings and mark old tables as superseded.
- **The gate may say NO-GO.** That is legitimate. Do not tune on gate seeds, and report the ablation.
- **Model-favorable synthetic data** (same-family realizations). State this as a limitation.
- **Runtime.** Use metrics-only simulation, plain floats in hot loops, the medium-run projection and the guard in WP4.
- **Ending cash** is inflated when OD is outstanding past the horizon. Report `outstanding_financing_at_horizon` and document it.
- **Windows encoding** (ground rule 3).
- **Stacked PRs.** The eventual PR targets `feat/historical-data-model-training` (PR #7), not `main`. `pyproject.toml`, `requirements.txt`, `ci.yml` and `README.md` are shared with earlier PRs, so expect trivial conflicts if those branches move.
- **`cash_threshold` semantics changed** under the same key. Document this in the docstring, README and validation report.
- **`objective_variants.py`** stays legacy (only the eligibility fix). `experiments/run_objective_comparison.py` must still import and run with a tiny count. Fix only what breaks.

### Critical files

- `src/decision_lab/simulator.py`
- `src/decision_lab/policies.py`
- `src/decision_lab/models.py`
- `src/decision_lab/behaviour.py`
- `src/decision_lab/engine.py`
- `tests/test_simulator.py`
- `api/main.py`

New:

- `src/decision_lab/{evaluation,gate,evidence,explain,ingest,report}.py`
- `experiments/run_implementation_gate.py`
- `experiments/run_decision_lab.py`
- `examples/*.csv`
- `docs/{implementation-gate-protocol,implementation-gate-result,financing-model-assumptions,csv-input-format}.md`
- `tests/test_{financing_model,policies,evaluation,gate,evidence_explain,ingest,api}.py`
