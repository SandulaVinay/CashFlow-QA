# Implementation Gate Result

Decision: **GO**

- Experiment: `gate-official-seed-20261201-20261130T235805Z`
- Protocol: `docs/implementation-gate-protocol.md` (SHA-256 `0e146e53364bceb89b20141ae92b93c1096ff7f5c78cb291830bb9ef486338a5`)
- Commit: `51dc5140287a0270cb81f03a47d918f963161206`; working tree dirty: `True`
- Source SHA-256: `473a3041c5c55d8f1288539ab3f2112248153bbfa0ae2086f2a5f383ef5ab390`
- Policy version: `decision-lab-v3`; model version: `payment-timing-v2+financing-terms-v2`
- Portfolios: 24; paired (portfolio, realization) units: 2400
- Calibrated optimizer: q = 0.75, penalty rate = 1.0/yr

> **Code-review re-run (supersedes 20261130T183628Z).** After the code review the official command was
> re-run unchanged (same protocol, seeds and grid; no parameter changes). Code changes since the previous run:
> the input models reject NaN/infinite numbers (API robustness); the calibration selection rule moved into a
> pure, unit-tested function (same rule); the rendered GO now carries an automatic cost caveat; and the CLI
> keeps the run history and hand-written sections when it rewrites this file. None of these changes a gate
> input. Every decision, criterion, calibration, summary and sensitivity number is identical to the previous
> run; only the cost-caveat paragraph is new.
>
> **Earlier supersede (20261130T181257Z to 20261130T183628Z).** That re-run followed the tester's bug fixes
> (explanation crashes on numeric ids, per-invoice explanation cost, an LLM-grounding bypass, ingestion
> gaps, optimizer defaults not matching the calibrated config, line-ending-dependent fingerprints, an
> overstated ablation statement) and reproduced every number. The first run's protocol hash `ffb79625...`
> was over CRLF bytes; `0e146e53...` is the LF form of the same, unchanged protocol.

## What the decision means

The optimizer met V0 and G1, G2 and G3 against every comparator on this synthetic protocol. This licenses continued build-out of the research prototype; it is not evidence of real-world performance.

**Cost caveat:** the optimizer's total action cost was higher than 4 of 5 comparators (+63.4% to +316.0%): `largest_first`, `earliest_due_first`, `highest_delay_risk_first`, `cash_threshold`. Against these it passed G2 through lower shortfall days only (option a); the pre-registered criteria accept a cost increase whenever shortfall falls by at least one day.

## Criteria

- V0 validity: WAIT had at least one shortfall day in 82.3% of pairs (pass; need >= 50%).
- d = optimizer minus comparator, per portfolio (mean over realizations); CI = 95% percentile bootstrap over portfolios.

| Comparator | mean dSF (days) | 95% CI dSF | mean dCost (INR) | 95% CI dCost | Cost change | G1 | G2 | G3 (share) | Pass |
|---|---:|---:|---:|---:|---:|:-:|:-:|:-:|:-:|
| largest_first | -10.36 | [-14.24, -6.55] | +157,307 | [+64,518, +277,117] | +63.4% | yes | yes (a) | yes (96%) | PASS |
| earliest_due_first | -21.80 | [-29.15, -14.57] | +308,065 | [+179,683, +470,692] | +316.0% | yes | yes (a) | yes (88%) | PASS |
| highest_delay_risk_first | -8.14 | [-11.08, -5.24] | +160,007 | [+72,368, +268,920] | +65.2% | yes | yes (a) | yes (88%) | PASS |
| cash_threshold | -14.57 | [-19.46, -9.80] | +242,295 | [+117,210, +401,733] | +148.4% | yes | yes (a) | yes (96%) | PASS |
| follow_up_plus_largest_first | -9.55 | [-14.09, -5.20] | -225,684 | [-355,041, -103,781] | -35.8% | yes | yes (a) (b) | yes (83%) | PASS |

## Ablation: optimizer_finance_only

Same statistics with follow-ups disabled. Ablation decision: **GO**.

| Comparator | mean dSF (days) | 95% CI dSF | mean dCost (INR) | 95% CI dCost | Cost change | G1 | G2 | G3 (share) | Pass |
|---|---:|---:|---:|---:|---:|:-:|:-:|:-:|:-:|
| largest_first | -10.36 | [-14.24, -6.55] | +157,307 | [+64,518, +277,117] | +63.4% | yes | yes (a) | yes (96%) | PASS |
| earliest_due_first | -21.80 | [-29.15, -14.57] | +308,065 | [+179,683, +470,692] | +316.0% | yes | yes (a) | yes (88%) | PASS |
| highest_delay_risk_first | -8.14 | [-11.08, -5.24] | +160,007 | [+72,368, +268,920] | +65.2% | yes | yes (a) | yes (88%) | PASS |
| cash_threshold | -14.57 | [-19.46, -9.80] | +242,295 | [+117,210, +401,733] | +148.4% | yes | yes (a) | yes (96%) | PASS |
| follow_up_plus_largest_first | -9.55 | [-14.09, -5.20] | -225,684 | [-355,041, -103,781] | -35.8% | yes | yes (a) (b) | yes (83%) | PASS |

Optimizer and ablation decisions were identical in 24 of 24 portfolios; the optimizer planned 0 follow-ups in total.

Follow-up not exercised in this gate (success probability below planning quantile); ablation is uninformative.

## Policy summary (main run, all pairs)

| Policy | mean SF days | p50 | p90 | share with SF | mean SF amount-days | mean min cash | mean financing cost | mean follow-up cost | mean total cost | mean unnecessary financing (amount / cost) | mean liquidity gained | mean stability |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| wait | 39.41 | 34.0 | 84.0 | 82.3% | 583,248,043 | -5,582,056 | 0 | 0 | 0 | 0 / 0 | 0 | 1.00 |
| follow_up_all | 32.57 | 24.0 | 81.0 | 75.8% | 436,508,036 | -2,171,499 | 0 | 462,500 | 462,500 | 0 / 0 | 3,410,558 | 1.00 |
| largest_first | 22.18 | 23.0 | 49.0 | 73.0% | 321,345,687 | -2,306,341 | 248,259 | 0 | 248,259 | 1,456,986 / 25,011 | 3,275,715 | 0.77 |
| earliest_due_first | 33.63 | 30.0 | 71.0 | 78.9% | 506,504,975 | -5,172,107 | 97,500 | 0 | 97,500 | 1,199,483 / 7,101 | 409,949 | 0.78 |
| highest_delay_risk_first | 19.97 | 19.0 | 46.0 | 73.3% | 271,143,134 | -1,067,063 | 245,559 | 0 | 245,559 | 1,192,200 / 19,844 | 4,514,993 | 0.75 |
| cash_threshold | 26.40 | 26.0 | 55.0 | 74.7% | 378,517,247 | -3,073,792 | 163,270 | 0 | 163,270 | 1,234,505 / 20,283 | 2,508,265 | 0.70 |
| follow_up_plus_largest_first | 21.38 | 19.0 | 50.0 | 71.6% | 276,855,528 | -112,735 | 175,333 | 455,917 | 631,250 | 1,045,470 / 17,148 | 5,469,321 | 0.99 |
| optimizer | 11.82 | 12.0 | 25.0 | 67.9% | 141,610,445 | 3,422,573 | 405,565 | 0 | 405,565 | 5,707,303 / 71,350 | 9,004,629 | 0.72 |
| optimizer_finance_only | 11.82 | 12.0 | 25.0 | 67.9% | 141,610,445 | 3,422,573 | 405,565 | 0 | 405,565 | 5,707,303 / 71,350 | 9,004,629 | 0.72 |

Amounts are INR. SF = cash-shortfall days (closing balance below the buffer).

## Calibration (held-out seeds)

- Portfolios: 20261101 (100), 20261102 (250), 20261103 (500), 20261104 (1000); 50 realizations each, buyer shocks on.
- Best comparator mean SF: 7.760 days; tolerance +0.25 days.
- Selection: lowest mean total action cost among non-inferior configs.

| q | penalty rate /yr | mean SF days | mean total cost (INR) | non-inferior | selected |
|---:|---:|---:|---:|:-:|:-:|
| 0.5 | 1.0 | 15.000 | 165,726 | no |  |
| 0.5 | 4.0 | 12.280 | 197,001 | no |  |
| 0.5 | 16.0 | 11.015 | 203,736 | no |  |
| 0.75 | 1.0 | 4.410 | 152,851 | yes | **yes** |
| 0.75 | 4.0 | 3.090 | 226,412 | yes |  |
| 0.75 | 16.0 | 2.285 | 250,843 | yes |  |
| 0.9 | 1.0 | 1.285 | 572,511 | yes |  |
| 0.9 | 4.0 | 0.535 | 693,728 | yes |  |
| 0.9 | 16.0 | 0.210 | 757,049 | yes |  |

| Comparator (calibration) | mean SF days | mean total cost (INR) |
|---|---:|---:|
| largest_first | 12.770 | 140,735 |
| earliest_due_first | 17.030 | 58,222 |
| highest_delay_risk_first | 8.705 | 217,987 |
| cash_threshold | 14.635 | 116,145 |
| follow_up_plus_largest_first | 7.760 | 517,918 |

## Sensitivity to unmodeled delay shocks (reported, not a criterion)

Decisions unchanged; every payment shifted by the shock; buyer shocks off; first 30 realization seeds per portfolio.

| Shock (days) | Policy | mean SF days | share with SF | mean min cash (INR) |
|---:|---|---:|---:|---:|
| 0 | wait | 33.35 | 76.1% | -2,353,060 |
| 0 | follow_up_all | 27.39 | 70.6% | 499,711 |
| 0 | largest_first | 17.82 | 68.9% | 412,989 |
| 0 | earliest_due_first | 28.31 | 74.3% | -2,013,449 |
| 0 | highest_delay_risk_first | 15.44 | 68.6% | 1,638,563 |
| 0 | cash_threshold | 21.10 | 70.1% | -211,303 |
| 0 | follow_up_plus_largest_first | 17.06 | 67.5% | 2,270,000 |
| 0 | optimizer | 9.18 | 62.4% | 5,595,244 |
| 0 | optimizer_finance_only | 9.18 | 62.4% | 5,595,244 |
| 7 | wait | 59.93 | 99.4% | -14,844,627 |
| 7 | follow_up_all | 46.16 | 90.1% | -8,357,969 |
| 7 | largest_first | 36.77 | 93.1% | -9,435,887 |
| 7 | earliest_due_first | 52.37 | 98.6% | -14,299,081 |
| 7 | highest_delay_risk_first | 34.73 | 93.9% | -7,867,907 |
| 7 | cash_threshold | 44.33 | 94.9% | -10,839,004 |
| 7 | follow_up_plus_largest_first | 31.73 | 85.0% | -5,408,607 |
| 7 | optimizer | 20.49 | 92.1% | -1,046,268 |
| 7 | optimizer_finance_only | 20.49 | 92.1% | -1,046,268 |
| 15 | wait | 81.43 | 100.0% | -31,779,298 |
| 15 | follow_up_all | 71.40 | 98.5% | -23,007,155 |
| 15 | largest_first | 69.87 | 100.0% | -25,076,369 |
| 15 | earliest_due_first | 77.72 | 100.0% | -30,939,243 |
| 15 | highest_delay_risk_first | 71.18 | 100.0% | -23,671,192 |
| 15 | cash_threshold | 74.64 | 100.0% | -26,975,587 |
| 15 | follow_up_plus_largest_first | 61.41 | 98.5% | -18,841,610 |
| 15 | optimizer | 58.34 | 100.0% | -14,536,086 |
| 15 | optimizer_finance_only | 58.34 | 100.0% | -14,536,086 |
| 30 | wait | 87.83 | 100.0% | -61,825,095 |
| 30 | follow_up_all | 87.76 | 100.0% | -53,077,656 |
| 30 | largest_first | 84.60 | 100.0% | -52,756,156 |
| 30 | earliest_due_first | 85.04 | 100.0% | -60,575,901 |
| 30 | highest_delay_risk_first | 84.88 | 100.0% | -51,258,035 |
| 30 | cash_threshold | 84.91 | 100.0% | -55,484,675 |
| 30 | follow_up_plus_largest_first | 85.11 | 100.0% | -47,201,031 |
| 30 | optimizer | 82.24 | 100.0% | -41,499,081 |
| 30 | optimizer_finance_only | 82.24 | 100.0% | -41,499,081 |

## Optimizer runtime by portfolio size

| Invoices | mean seconds per decision |
|---:|---:|
| 100 | 0.006 |
| 250 | 0.033 |
| 500 | 0.123 |
| 1000 | 0.295 |

## Elapsed time per phase

| Phase | seconds |
|---|---:|
| calibration | 10.2 |
| decisions | 5.8 |
| main_run | 69.1 |
| stability | 12.0 |
| sensitivity | 84.0 |
| bootstrap | 0.8 |
| total | 182.2 |

## Limitations

- Synthetic data only: realizations are drawn from the same distribution family as the planning model. Unmodeled buyer shocks and the extra-shock sensitivity are the only mitigations.
- Static decisions: every action is taken on day 0; no re-decisions during the 13 weeks.
- No real data: no real payment histories, financing terms or MSME cash books were used.
- No commits at run time: the run is identified by the protocol SHA-256, source SHA-256 and the dirty working-tree flag rather than a clean commit.
- The percentile bootstrap over a small number of portfolio clusters can under-cover; G3 is the robustness guard.

## Full configuration

```
portfolio_sizes = [100, 250, 500, 1000]
portfolios_per_size = 6
realizations = 100
sensitivity_realizations = 30
sensitivity_shocks = [7, 15, 30]
seed = 20261201
calibration_seed = 20261101
calibration_realizations = 50
risk_quantile_grid = [0.5, 0.75, 0.9]
penalty_rate_grid = [1.0, 4.0, 16.0]
buyer_shock_probability = 0.1
buyer_shock_days = [7, 30]
bootstrap_resamples = 5000
```

## Run history

- 20261130T181257Z (superseded): same command -> GO (runtime 160 s, protocol SHA-256 over CRLF bytes `ffb79625262e5e18ac2e85dbf04497e0cf04e5dfaa6c154de2186877116a5b92`, source SHA-256 `5bcd744cab65e931201957cba8f1d99a3ef748f1eaf496e018f3864cbfd58f78`). Superseded by the re-run below after the tester's bug fixes (see the note at the top); results identical.
- 20261130T183628Z: `python experiments/run_implementation_gate.py --portfolio-sizes 100 250 500 1000 --portfolios-per-size 6 --realizations 100 --sensitivity-realizations 30 --sensitivity-shocks 7 15 30 --seed 20261201 --calibration-seed 20261101 --calibration-realizations 50 --risk-quantile-grid 0.5 0.75 0.9 --penalty-rate-grid 1 4 16 --bootstrap-resamples 5000 --write-decision-doc` -> GO (runtime 178 s, protocol SHA-256 `0e146e53364bceb89b20141ae92b93c1096ff7f5c78cb291830bb9ef486338a5`, source SHA-256 `32d9f0081ec48a0f5ba1de4fd7f9b4ac99618033e540c0ce78b1845ad462cbf2`). Superseded by the code-review re-run below; results identical.
- 20261130T235805Z: `python experiments/run_implementation_gate.py --portfolio-sizes 100 250 500 1000 --portfolios-per-size 6 --realizations 100 --sensitivity-realizations 30 --sensitivity-shocks 7 15 30 --seed 20261201 --calibration-seed 20261101 --calibration-realizations 50 --risk-quantile-grid 0.5 0.75 0.9 --penalty-rate-grid 1 4 16 --bootstrap-resamples 5000 --write-decision-doc` -> GO (runtime 182 s, protocol SHA-256 `0e146e53364bceb89b20141ae92b93c1096ff7f5c78cb291830bb9ef486338a5`, source SHA-256 `473a3041c5c55d8f1288539ab3f2112248153bbfa0ae2086f2a5f383ef5ab390`).

## Analyst notes (added by hand after the run; no numbers changed)

- **What the GO does and does not show (post-hoc code-review check; NOT part of the protocol and not a gate
  result).** On 8 non-gate portfolios (seeds 555000-555007, sizes 100-1000, 30 realizations each, buyer shocks
  on, the same `evaluate_on_realization` and `evaluate_gate_criteria` code), two naive policies that are not in
  the protocol also met every GO criterion against all five comparators: "finance every feasible invoice"
  (TReDS, else OD within the facility; mean dSF -14.7 to -32.5 days, cost change +178% to +1,585%) and "TReDS
  every feasible invoice" (dSF -12.7 to -30.5, cost +59% to +862%). On the same portfolios the optimizer had
  dSF -9.4 to -27.3 at +92% to +287% (and -36% versus `follow_up_plus_largest_first`). G2 option (a) and G3
  put no limit on cost once shortfall falls by a day, so this protocol cannot separate a timing-aware
  optimizer from simply financing more. The GO therefore shows that the optimizer cuts shortfall days relative
  to the five gap-sizing baselines at a moderate extra cost. It does not show cost efficiency. A future
  protocol version should add a cost-matched or finance-more comparator, or a cost-bounded criterion.

- **How the GO was earned.** Every comparator was passed through G2 option (a), lower shortfall days
  (mean dSF between -8.1 and -21.8 days). Against four of the five comparators the optimizer was **more
  expensive** (total action cost +63% to +316%, cost CI entirely above zero); only against
  `follow_up_plus_largest_first` was it also cheaper (-35.8%). The optimizer also has the largest mean
  unnecessary financing (INR 5,707,303 versus INR 1.0-1.5 million for the baselines), because it protects the
  buffer at the 75th-percentile payment day. The pre-registered rule accepts this trade-off; readers who weight
  cost more heavily should read the cost columns.
- **Follow-up was not exercised** (see the ablation section): every gate portfolio has a follow-up success
  probability between 0.33 and 0.66, below q = 0.75, so the optimizer planned no follow-ups and the ablation is
  uninformative. This run provides no evidence about the optimizer's follow-up planning.
- **Advantage grows with portfolio size.** Versus `highest_delay_risk_first`, mean dSF is about -3.6 days for
  100-invoice portfolios and -9 to -10 days for 250-1000 invoices.
- **Sensitivity.** Under unmodeled +15 and +30 day shocks every policy is short in 100% of pairs; the optimizer
  still has the fewest shortfall days and the highest minimum cash.
- **Horizon accounting.** OD advances repaid after the 91-day horizon are charged interest only up to the
  horizon; metrics now also report `ending_cash_net_of_outstanding_financing`.
- **Registered default.** `POLICIES["optimizer"]` now uses this calibrated configuration (q = 0.75, rate 1.0).
- **Scope.** This GO licenses further work on the research prototype under the stated limitations. It is not
  evidence of performance on real MSME portfolios.
