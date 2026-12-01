# Implementation Gate Protocol v2 (cost-bounded)

> Status: **PRE-REGISTERED (2026-12-01)**, written before any v2 code ran. The official run records this file's SHA-256 (LF-normalised). Do not edit after the official run; changes need a v3.

## 1. Why v2 exists

The v1 gate ([protocol](implementation-gate-protocol.md), [result](implementation-gate-result.md)) returned GO, but its criteria put no limit on cost once shortfall days fell by at least one day. A post-hoc check showed that naive "finance every feasible invoice" policies also met every v1 criterion. Also, v1 drew follow-up success probabilities (0.3–0.7) below every planning quantile the calibration could pick except 0.5, so follow-up planning was never exercised.

v2 asks the question the research conclusion actually poses:

> Does the optimizer protect liquidity **at an acceptable cost**: better total economic cost than every comparator, including policies that simply finance everything, without being worse on liquidity than the gap-filling baselines?

v1 and its result stay unchanged and reproducible. v2 is a separate configuration, a separate command and a separate result doc.

## 2. What changes from v1

| Item | v1 | v2 |
|---|---|---|
| Comparators | 5 gap-filling baselines | the same 5 (**liquidity-guard comparators**) plus 2 **over-financing comparators**: `finance_all_feasible`, `treds_all_feasible` |
| Improvement criterion | fewer shortfall days at any cost (G2a), or ≥10% cheaper (G2b) | lower **total economic cost** J at a priced shortfall (E1–E3) |
| Liquidity criterion | non-inferiority vs all comparators (G1) | non-inferiority vs the 5 guard comparators only (L1) |
| Calibration objective | cheapest config that is non-inferior on shortfall days | lowest mean J(0.36) among configs non-inferior on shortfall days |
| Penalty-rate grid | 1, 4, 16 | 0.36, 1, 4, 16 |
| Follow-up success probability | U(0.30, 0.70) | U(0.40, 0.95) |
| Gate seed / calibration seed | 20261201 / 20261101 | **20261215 / 20261115** (fresh; never used before) |

Everything else is identical to v1, including:
- generator, simulator, financing terms and policies;
- portfolio sizes (100, 250, 500, 1,000), 6 portfolios per size (24), 100 paired realizations per portfolio;
- buyer shocks (probability 0.10, 7–30 days);
- sensitivity (30 realizations; extra shocks 7, 15, 30 days);
- 5,000 bootstrap resamples, the V0 validity check, and the paired design.

## 3. Over-financing comparators

- `finance_all_feasible`: visit invoices by amount descending (ties by `invoice_id`). Finance each with `choose_financing`: TReDS when TReDS-feasible, otherwise OD, then OTHER, while the facility allows. Leave the rest as WAIT. No gap test.
- `treds_all_feasible`: put every TReDS-feasible invoice on TReDS; leave the rest as WAIT. No gap test.

Both are decided once on day 0 from the nominal scenario, like every other policy.

## 4. Priced shortfall and total economic cost

For each (portfolio, realization) and policy:

    J_r = financing_cost + follow_up_cost + (r / 365) * shortfall_amount_days

`shortfall_amount_days` is the sum over days of `max(0, buffer − closing balance)` in rupees. `r` is the annual price of a rupee kept below the buffer:

- **Primary price r = 0.36 (36% a year).**
- **Robustness prices r = 0.24 and r = 0.60.**

This is a modelling assumption. It stands in for the cost of covering a gap below the buffer with emergency liquidity, such as penal interest, delayed statutory or supplier payments, or informal borrowing. For comparison, the MSMED Act sets interest on delayed payments to MSMEs at three times the RBI bank rate. The range brackets plausible emergency costs. It is not a measured market rate.

## 5. Decision criteria (pre-registered)

Notation, for comparator K and portfolio p:
- `dJ_p(r) = mean_r(J_opt − J_K)`
- `dSF_p = mean_r(SF_opt − SF_K)`

CI is the 95% paired percentile bootstrap over the 24 per-portfolio means (5,000 resamples, seeded with the gate seed), as in v1.

| Check | Applies to | Condition |
|---|---|---|
| **V0 validity** | all | WAIT has ≥ 1 shortfall day in ≥ 50% of pairs. Otherwise the result is **INVALID**. |
| **E1 economic superiority** | all 7 comparators | mean_p dJ_p(0.36) < 0 **and** CI upper bound < 0 |
| **E2 price robustness** | all 7 comparators | mean_p dJ_p(0.24) < 0 **and** mean_p dJ_p(0.60) < 0 |
| **E3 consistency** | all 7 comparators | dJ_p(0.36) ≤ 0 in ≥ 75% of portfolios |
| **L1 liquidity non-inferiority** | the 5 guard comparators | mean_p dSF_p ≤ 0.5 days **and** CI upper bound ≤ 1.0 day (v1 G1 unchanged) |

- **GO** if V0 holds, E1, E2 and E3 hold against all 7 comparators, and L1 holds against all 5 guard comparators.
- **NO-GO** otherwise.
- L1 is not applied to the over-financing comparators. They buy near-zero shortfall at any price, which is exactly what E1–E3 test.

`optimizer_finance_only` is reported with the same statistics as an ablation. It is not part of the decision.

**Follow-up exercise** is reported but is not a criterion:
- the number of portfolios where `optimizer` planned at least one follow-up;
- the number of portfolios where `optimizer` and `optimizer_finance_only` decided identically.

The ablation is called informative only if they differ in at least one portfolio.

Also reported, not criteria:
- v1-style shortfall-day and cost differences;
- per-policy summaries;
- shock sensitivity;
- decision stability;
- runtime.

## 6. Calibration (held-out)

- One calibration portfolio per size, with seeds `20261115 + k`. Each has 50 realizations with buyer shocks on.
- Grid: q ∈ {0.5, 0.75, 0.9} × penalty rate ∈ {0.36, 1, 4, 16} per year.
- **Selection rule:** among configs whose mean shortfall days ≤ the best guard comparator's mean shortfall days + 0.25, pick the lowest mean J(0.36). If none qualifies, pick the lowest mean J(0.36) overall.
- Ties go to the smaller q, then the smaller rate.

## 7. Procedure and integrity rules

1. This document is written before any v2 code runs.
2. The v2 code adds only the following:
   - the two comparator policies;
   - the J metric;
   - the v2 decision rule and calibration objective;
   - the v2 configuration (seeds, grid, follow-up range);
   - the CLI switch and the report.

   The optimizer, the simulator, the existing policies and the v1 path are not changed.
3. Before the official run, only these are allowed:
   - unit tests;
   - `--protocol v2 --quick`;
   - one timing check on seed 999 (not a gate or calibration seed).
4. **Official command:**

        python experiments/run_implementation_gate.py --protocol v2 --write-decision-doc

   It runs the configuration in sections 2 and 6 and writes `docs/implementation-gate-result-v2.md`.
5. **One official run.** No parameter, criterion or optimizer change after seeing the results. A re-run is allowed only to fix a bug, with the same command and seeds and a labelled supersede note.
6. NO-GO is a legitimate outcome. Under NO-GO, the decision doc states that the optimizer is not shown to be cost-efficient, and that further optimizer work needs a new protocol version.

## 8. Known limitations (stated in advance)

- Synthetic data only. Realizations come from the same model family the policies plan with; buyer shocks and the sensitivity runs are the only mitigation.
- The shortfall price is assumed, not measured. E2 checks that the conclusion holds across a 2.5× price range.
- Static day-0 decisions; no re-decisions inside the 13 weeks.
- 24 portfolio clusters; a percentile bootstrap can under-cover. E3 is the robustness guard.
