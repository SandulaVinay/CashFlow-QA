# Calculation Validation Report (financing-terms-v2)

## Scope and status

This report records deterministic checks for the MSME Receivables Decision Lab snapshot. Demo inputs, payment timing, and financing offers are synthetic engineering assumptions. No results below establish real-world forecast accuracy or financing performance.

The project has a daily cash roll-forward, shared payment realizations for policy comparison, a transparent expected-payment baseline, and regression tests. Version 0.2.0 (policy version `decision-lab-v3`, model version `payment-timing-v2+financing-terms-v2`) changes the financing semantics; see [Financing model assumptions](financing-model-assumptions.md). The full suite (`pytest -q`) passes, including the hand calculations below.

## Hand-calculated cases

| Case | Hand calculation | Expected result |
|---|---|---:|
| Pure collection | Opening cash ₹1,000 + ₹200 collection | Ending ₹1,200; minimum ₹1,000 |
| Pure obligation | Opening cash ₹1,000 − ₹200 obligation | Ending ₹800; minimum ₹800 |
| Wait | ₹1,000 opening − ₹300 obligation + ₹600 collection | ₹700 after the obligation; ₹1,300 after collection |
| TReDS (without recourse) | ₹10,00,000 invoice; 98% advance; 12% annual rate; due day 30; buyer pays on day 40; no fee | Advance ₹9,80,000; discount ₹9,665.75 (30-day tenor); residual ₹20,000 released on day 30 |
| OD (with recourse) | Opening ₹10,00,000; ₹10,00,000 invoice; 100% advance; 14% annual rate; due day 30; buyer pays on day 40 | Day 0 ₹20,00,000; day 40 interest ₹15,342.47 |
| Follow-up | Due day 20; acceleration 10 days | Base day 25 → collected day 20 (not before due); base day 40 → day 30 |

**TReDS.** Day-zero cash is ₹10,00,000 + ₹9,80,000 − ₹9,665.75 = ₹19,70,334.25. The discount is ₹9,80,000 × 12% × 30 / 365 = ₹9,665.75: it runs over the due-day tenor, because TReDS is modeled as factoring without recourse and the buyer pays the financier on the due date. The ₹20,000 residual is released on day 30, so ending cash on a 45-day horizon is ₹19,90,334.25. The buyer's actual payment day (40) changes neither the cost nor the cash curve. (Before v0.2.0 the discount ran over 40 expected days, ₹12,887.67, and the residual waited for the buyer; that is superseded.)

**OD.** Day-zero cash is ₹20,00,000. On day 40 the buyer pays ₹10,00,000, the advance of ₹10,00,000 is repaid and interest of ₹10,00,000 × 14% × 40 / 365 = ₹15,342.47 is paid, so ending cash (H = 45) is ₹19,84,657.53. If the buyer paid after the horizon (day 60, H = 45), the metrics would count interest accrued to the horizon (₹17,260.27) and report ₹10,00,000 outstanding; ending cash would then be inflated by the outstanding advance.

**Follow-up.** A successful follow-up moves payment to `min(r, max(due day, r − 10))`. A failed follow-up (success probability 0) keeps payment on day r but still charges the follow-up cost on day 0; with a ₹1,000 cost, day-0 cash falls from ₹10,00,000 to ₹9,99,000.

These cases are enforced by `tests/test_simulator.py::test_hand_calculated_treds_advance_cost_and_residual_settlement` and `tests/test_financing_model.py`.

## Corrections embodied in the code

- **Financing formula / business assumption:** the unadvanced balance is a residual receivable rather than a financing fee. Interest and explicit fees are modeled separately.
- **Payment timing:** expected payment day reflects the modeled late probability and non-negative conditional delay distribution. TReDS tenor is the due-day tenor; OD/OTHER tenor is the realized (or planned) payment day.
- **Follow-up:** the simulator and `realized_payment_day(follow_up=True)` now agree: a follow-up never moves payment before the due date.
- **Facility limits:** `facility_limit` caps total advances per source across the portfolio; violations are rejected.
- **Horizon handling:** a payment after the simulation horizon is not moved forward to the last day of the horizon.
- **Reproducibility:** invoice-specific random streams use a stable SHA-256-derived seed.
- **Action validation:** unknown or duplicate invoice actions, invalid financing sources, TReDS actions for ineligible invoices and TReDS actions for overdue or due-today invoices are rejected.
- **Leakage prevention:** policy comparisons pass the same realized payment path to every policy. Policies never read the realization seed, realized payment days or follow-up success draws (tested by monkeypatching those functions to raise).

## Current seed-42 synthetic demo

Values below were produced by running `python experiments/run_mvp.py` on the v0.2.0 code (demo: follow-up success probability 1.0, follow-up cost 0, known delay shock 5 days). The registered optimizers use the gate-calibrated configuration (risk quantile 0.75, shortfall penalty rate 1.0 a year).

| Policy | Minimum cash | Shortfall days | Financing cost | Amount financed | Follow-ups |
|---|---:|---:|---:|---:|---:|
| wait | -₹9,00,000 | 20 | ₹0 | ₹0 | 0 |
| follow_up_all | -₹2,00,000 | 15 | ₹0 | ₹0 | 12 |
| largest_first | ₹16,31,442 | 0 | ₹18,558 | ₹32,34,000 | 0 |
| earliest_due_first | ₹13,33,812 | 0 | ₹16,188 | ₹28,64,000 | 0 |
| highest_delay_risk_first | ₹18,21,414 | 0 | ₹22,586 | ₹27,44,000 | 0 |
| cash_threshold | ₹16,31,442 | 0 | ₹18,558 | ₹32,34,000 | 0 |
| follow_up_plus_largest_first | ₹15,54,141 | 0 | ₹9,859 | ₹17,64,000 | 11 |
| optimizer | ₹6,76,491 | 3 | ₹5,509 | ₹8,82,000 | 11 |
| optimizer_finance_only | ₹10,42,344 | 0 | ₹17,656 | ₹19,60,000 | 0 |

With the calibrated (lower) shortfall penalty the optimizer finances less on this demo and accepts 3 shortfall days on the simulated realization; its finance-only ablation has none. This is one synthetic scenario. `cash_threshold` equals `largest_first` here only because the demo's first breach falls inside the 30-day lookahead. It does not show that any policy generally outperforms another; the multi-portfolio evidence is the [implementation gate result](implementation-gate-result.md).

## Previously recorded 500-scenario benchmark (superseded by financing-terms-v2)

> Superseded by financing-terms-v2: these numbers were produced with the pre-v0.2.0 TReDS formula, TReDS-only policies and the exact-search optimizer. They are kept for history only and are not comparable with current results.

The earlier working copy contained a timing-aligned benchmark across 500 synthetic scenarios (seeds 20260930–20261429), with a common realized payment path shared across policies in each scenario and no financing fees. The recorded summary was:

| Policy | Scenarios with any shortfall | Shortfall days (median / p90) | Financing cost (median / p90) |
|---|---:|---:|---:|
| Wait | 203 / 500 | 0 / 53 | ₹0 / ₹0 |
| Largest first | 61 / 500 | 0 / 6 | ₹18,426 / ₹76,591 |
| Earliest due first | 83 / 500 | 0 / 13 | ₹8,657 / ₹64,384 |
| Highest delay risk first | 59 / 500 | 0 / 3 | ₹16,561 / ₹81,208 |
| Cash threshold | 61 / 500 | 0 / 6 | ₹18,426 / ₹76,591 |
| Optimizer | 77 / 500 | 0 / 8 | ₹0 / ₹45,590 |

The optimizer had more realized shortfall days than the best baseline in 24 scenarios and higher cost than a baseline with equal or fewer shortfall days in 60 scenarios. The timing-aligned calculation reduced average timing bias, but the optimizer's realized shortfall frequency increased relative to the earlier run. This is evidence of a cost/liquidity trade-off in the synthetic setup, not a production recommendation. Timestamped report artifacts are generated locally by the experiment scripts and are not all included in this PR.

## Remaining research limits

- The payment-delay heuristic is not a calibrated probability model, and the gate's realizations come from the same model family the policies plan with.
- Benchmark data is synthetic; no company history has been validated.
- Follow-up and OD are now benchmarked (follow-up with probabilistic success and cost; OD with recourse, realized tenor and a portfolio facility limit), but `FINANCE_OTHER` is still not a full facility model (no drawdown schedule, covenants or renewal).
- Facility limits exist per source; there are no buyer-level TReDS limits, partial-invoice financing or pooling.
- There is no exact-search limit any more: optimizer v2 is a greedy heuristic with pruning and no optimality guarantee.
- All actions are taken on day 0; there are no re-decisions during the horizon.
- Full historical policy replay, data-source validation, and counterfactual evaluation on real outcomes remain future work.

Reproduce the current demo and synthetic benchmark with:

```powershell
python experiments/run_mvp.py
python experiments/run_benchmark.py --scenario-count 500 --seed 20260930
python experiments/run_implementation_gate.py --quick
python -m pytest -q
```
