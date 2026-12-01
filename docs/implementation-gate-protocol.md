# Implementation Gate Protocol (v1)

> Status: pre-registered. This file was written to disk **before** the official gate run.
> The gate CLI records this file's SHA-256 in the result. Any change to the
> criteria, configuration or procedure after the official run requires a new
> protocol version and a new run.

## Purpose

Decide, on synthetic data only, whether the timing-aware optimizer (`optimizer`, decision-lab-v3)
improves on simple treasury rules enough to justify building the research prototype further.
The outcome is **GO**, **NO-GO** or **INVALID**. NO-GO and INVALID are legitimate completed outcomes.

## Versions

- Policy version: `decision-lab-v3`
- Model version: `payment-timing-v2+financing-terms-v2` (see `docs/financing-model-assumptions.md`)
- Implementation: `src/decision_lab/gate.py`, `src/decision_lab/evaluation.py`, `src/decision_lab/policies.py`,
  `src/decision_lab/simulator.py`, `src/decision_lab/data.py::generate_gate_portfolio`
- CLI: `experiments/run_implementation_gate.py`

## Configuration

| Parameter | Value |
|---|---|
| Portfolio sizes (invoices) | 100, 250, 500, 1000 |
| Portfolios per size | 6 (24 portfolios) |
| Paired realizations per portfolio | 100 (2,400 paired units) |
| Horizon | 91 days (13 weeks) |
| Gate seed | 20261201 (portfolio p uses seed 20261201 + p, size `sizes[p % 4]`) |
| Calibration seed | 20261101 (4 held-out portfolios, seed 20261101 + k, one per size) |
| Calibration realizations | 50 per calibration portfolio |
| Risk-quantile grid q | 0.5, 0.75, 0.9 |
| Shortfall-penalty grid (annual rate) | 1, 4, 16 |
| Unmodeled buyer shock | probability 0.10 per buyer per realization, +U{7..30} days |
| Sensitivity shocks | 7, 15, 30 days (plus the 0-day reference), 30 realizations each |
| Bootstrap | 5,000 percentile resamples, `random.Random(20261201)` |

**Official command** (run once, after `pytest -q` passes and this file exists):

```
python experiments/run_implementation_gate.py --portfolio-sizes 100 250 500 1000 --portfolios-per-size 6 --realizations 100 --sensitivity-realizations 30 --sensitivity-shocks 7 15 30 --seed 20261201 --calibration-seed 20261101 --calibration-realizations 50 --risk-quantile-grid 0.5 0.75 0.9 --penalty-rate-grid 1 4 16 --bootstrap-resamples 5000 --write-decision-doc
```

## Synthetic portfolio generator

`generate_gate_portfolio(seed, invoice_count)` with `rng = random.Random(seed)`, as-of 2026-10-01:

- Buyers: `max(8, invoice_count // 12)`, each with late rate U(0.1, 0.9), average delay U(5, 45) days,
  delay sd U(3, 20) days, on TReDS with probability 0.6, history count from {0, 2, 4, 8, 15, 30, 60}.
  Invoices pick buyers with weights `1/(k+1)` (concentration).
- Invoices: amount `round(clip(lognormal(log 300,000, 0.8), 25,000, 5,000,000), -3)`; due date
  as-of + U{-15..75} days; invoice date = due minus {30, 45, 60, 90} days, capped at the as-of date;
  TReDS-eligible iff the buyer is on TReDS.
- Obligations: total `U(0.85, 1.15) x receivables`: payroll 30% (days 7, 37, 67), suppliers 45% weekly
  (days 3, 10, ..., 87, weights U(0.7, 1.3) renormalized), tax 15% (days 20, 50, 80), EMI/rent 10% (days 5, 35, 65).
- Cash: opening `U(0.05, 0.20) x receivables`; buffer `U(0.04, 0.10) x receivables`.
- Offers: TReDS rate U(8%, 14%), fee 0, advance 1.0, per-invoice cap 5,000,000, no facility limit;
  OD rate U(11%, 18%), fee 0, advance U(0.75, 0.90), per-invoice cap 5,000,000, facility `U(0.15, 0.35) x receivables`.
- Follow-up: acceleration {3, 7, 10, 14} days, success probability U(0.3, 0.7), cost 1,000 per invoice.
- Known delay shock 0. Scenario seed = portfolio seed.

## Policies

- References: `wait`, `follow_up_all`.
- Comparators (`GATE_COMPARATORS`): `largest_first`, `earliest_due_first` (oldest overdue first),
  `highest_delay_risk_first`, `cash_threshold` (30-day reactive treasurer), `follow_up_plus_largest_first`.
- Candidate: `optimizer` (calibrated `OptimizerConfig`), ablation `optimizer_finance_only`
  (same calibrated config, follow-ups disabled).

All policies decide once, on day 0, on the nominal scenario. They never see realized payment days,
the realization seed, buyer shocks or follow-up success draws.

## Procedure

1. **Calibration (held out).** On the 4 calibration portfolios, with `calibration_realizations` paired
   realizations each and the buyer shock enabled, compute for every grid config (q, rate) the optimizer's
   mean shortfall days and mean total action cost (financing + follow-up), and the same for each comparator.
   **Selection rule:** among configs with `mean_SF_opt <= min_K mean_SF_K + 0.25`, choose the lowest mean
   total action cost. If none qualify, choose the lowest mean SF. Ties go to lower cost, then smaller q,
   then smaller rate. The chosen config is used for both `optimizer` and `optimizer_finance_only`.
2. **Gate run.** For portfolios p = 0..23 (seed `20261201 + p`, size `sizes[p % 4]`), decide each policy
   once. For r in 0..99, draw a realization with `sample_realization(..., realization_seed(20261201, p, r),
   0.10, (7, 30))` where `realization_seed(base, p, r) = base*1_000_003 + p*10_007 + r`, and replay every
   policy's fixed actions on it (metrics only), with WAIT as the reference. Compute decision stability per
   (portfolio, policy): mean Jaccard similarity of non-WAIT decisions under (a) known delay shock + 3 days
   and (b) opening cash x 0.95.
3. **Sensitivity** (reported, not a criterion). For each shock in (0, 7, 15, 30), use the first 30
   realization seeds with every payment shifted by the shock, buyer shocks off and decisions unchanged.
   Report per policy and shock: mean shortfall days, share of pairs with any shortfall, mean minimum cash.

## Pre-registered criteria (verbatim)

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
- **Ablation.** `optimizer_finance_only` is reported with the same statistics. The result doc must state whether a GO depends on follow-up.
- **Under NO-GO**, the result doc states that application build-out beyond the research prototype stops, and that further objective or model changes require a new protocol version. Under INVALID, the doc says so and which V0 number failed.

Implementation detail: the bootstrap draws the same resampled portfolio indices for dSF and dC (paired
resampling), with a fresh `random.Random(config.seed)` per comparator.

## Statistical notes

- Requiring every comparator is an intersection-union test, so no multiplicity correction is needed.
- The percentile bootstrap with 24 clusters can under-cover; G3 is the robustness guard.
- The realizations come from the same distribution family as the planning model. Unmodeled buyer shocks
  and the extra-shock sensitivity are the mitigations, and this is a stated limitation.

## Reported metrics per policy

Mean/p50/p90 shortfall days and the share of pairs with any shortfall; mean shortfall amount-days and mean
minimum cash; mean financing, follow-up and total action cost; mean unnecessary financing (amount and cost);
mean liquidity gained versus WAIT; mean decision stability; the sensitivity table; optimizer runtime by size.

## Integrity rules

- No tuning after seeing official gate results. The generator's validity parameters may be adjusted only by
  looking at calibration seeds (to satisfy V0), before the official run.
- If a bug is found after the official run, fix it, note it in the result doc's "Run history" section, and
  re-run the same protocol.
- No git commits are made at run time (orchestrator constraint). The result records `git rev-parse HEAD`,
  `working_tree_dirty`, the source SHA-256 and this file's SHA-256 instead.

## Pre-run checks and runtime adjustments

Recorded before the official run (2026-11-30):

1. **Test suite.** `pytest -q` passed (103 tests) on the implementation being run.
2. **V0 pre-check on calibration seeds only.** WAIT (no actions) on the 4 calibration portfolios
   (seeds 20261101-20261104, sizes 100/250/500/1000, 50 realizations each, buyer shocks on) had at least one
   shortfall day in 90.5% of pairs (100%, 100%, 100%, 62% by size). This is above the 50% validity bar, so
   **no generator parameter was adjusted**.
3. **Medium timing run.** `--portfolio-sizes 100 1000 --portfolios-per-size 1 --realizations 20` was run with
   `--seed 777` (deliberately *not* the gate seed, so no gate portfolio was evaluated before the official run)
   and the default calibration seed. It took 16.4 s (calibration 7.9 s, main 1.2 s, sensitivity 6.6 s,
   stability 0.4 s). Scaling by invoice-realizations projects roughly 2.5-3 minutes for the official
   configuration, well under the 10-minute guard.
4. **Runtime adjustments: none.** `sensitivity_realizations` stays 30 and `calibration_realizations` stays 50.
   The official configuration is exactly the one in the table above.
5. **Observed before the run (for transparency).** The medium run on seed 777 (2 non-gate portfolios) returned
   NO-GO. No policy, optimizer, criterion or generator change was made after seeing it.
