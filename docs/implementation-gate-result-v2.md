# Implementation Gate Result: Protocol v2 (cost-bounded)

Decision: **NO-GO**

- Experiment: `gate-v2-official-seed-20261215-20261201T014621Z`
- Protocol: `docs/implementation-gate-protocol-v2.md` (SHA-256 `d3e7ac3fc2c0ab9af5d2421bfd551337bd05caf7605f303dbb6ec388c19f16c2`)
- Commit: `3ed1c8aaa46df8a8e4361e6021db210eceac6252`; working tree dirty: `False`
- Source SHA-256: `9b6a3c4a10cb899f82bc4cd17e605ce0e826f5886980c26e669f81e3d6a2f64a`
- Policy version: `decision-lab-v3`; model version: `payment-timing-v2+financing-terms-v2`
- Portfolios: 24; paired (portfolio, realization) units: 2400
- Calibrated optimizer: q = 0.75, penalty rate = 0.36/yr
- Shortfall price: primary r = 0.36/yr; robustness r = 0.24, 0.6/yr. J_r = financing cost + follow-up cost + (r/365) x shortfall rupee-days.

## What the decision means

The optimizer did not meet every pre-registered v2 criterion against every comparator, so it is not shown to be cost-efficient on this protocol. Further optimizer work needs a new protocol version and a new run; the v1 GO (lower shortfall days at higher cost) is unchanged but does not establish cost efficiency.

## Criteria

- V0 validity: WAIT had at least one shortfall day in 85.7% of pairs (pass; need >= 50%).
- d = optimizer minus comparator, per portfolio (mean over realizations); CI = 95% paired percentile bootstrap over portfolios. Negative dJ means the optimizer is cheaper in total economic cost.
- E1-E3 apply to all comparators; L1 (shortfall-day non-inferiority) applies to the guard comparators only.

| Comparator | role | mean dJ(r=0.36) (INR) | 95% CI dJ | mean dJ(r=0.24) | mean dJ(r=0.6) | E3 share | mean dSF (days) | 95% CI dSF | E1 | E2 | E3 | L1 | Pass |
|---|---|---:|---:|---:|---:|---:|---:|---:|:-:|:-:|:-:|:-:|:-:|
| largest_first | guard | -61,272 | [-144,846, +6,638] | -12,472 | -158,871 | 75% | -6.20 | [-9.72, -3.14] | no | yes | yes | yes | FAIL |
| earliest_due_first | guard | -165,047 | [-353,310, -18,500] | -24,679 | -445,782 | 75% | -18.28 | [-24.58, -12.21] | yes | yes | yes | yes | PASS |
| highest_delay_risk_first | guard | -20,864 | [-85,106, +28,730] | +4,321 | -71,233 | 54% | -4.83 | [-7.39, -2.40] | no | no | no | yes | FAIL |
| cash_threshold | guard | -74,333 | [-192,123, +14,672] | +4,202 | -231,404 | 71% | -9.06 | [-13.49, -5.15] | no | no | no | yes | FAIL |
| follow_up_plus_largest_first | guard | -388,026 | [-539,236, -260,560] | -347,943 | -468,191 | 100% | -5.26 | [-9.19, -1.78] | yes | yes | yes | yes | PASS |
| finance_all_feasible | over-financing | -1,272,250 | [-1,696,517, -882,178] | -1,314,541 | -1,187,668 | 100% | +8.73 | [+6.38, +11.01] | yes | yes | yes | n/a | PASS |
| treds_all_feasible | over-financing | -624,696 | [-910,377, -375,666] | -644,849 | -584,388 | 92% | +4.59 | [+1.22, +7.55] | yes | yes | yes | n/a | PASS |

### Failed criteria

- E1 failed vs largest_first: mean dJ(r=0.36) -61,272 INR, CI upper +6,638 (need both < 0)
- E1 failed vs highest_delay_risk_first: mean dJ(r=0.36) -20,864 INR, CI upper +28,730 (need both < 0)
- E2 failed vs highest_delay_risk_first: mean dJ r=0.24: +4,321, r=0.6: -71,233 INR (need all < 0)
- E3 failed vs highest_delay_risk_first: dJ <= 0 in 54% of portfolios (need >= 75%)
- E1 failed vs cash_threshold: mean dJ(r=0.36) -74,333 INR, CI upper +14,672 (need both < 0)
- E2 failed vs cash_threshold: mean dJ r=0.24: +4,202, r=0.6: -231,404 INR (need all < 0)
- E3 failed vs cash_threshold: dJ <= 0 in 71% of portfolios (need >= 75%)

## Follow-up exercise and ablation (reported, not a criterion)

The optimizer planned follow-ups in 6 of 24 portfolios (1177 follow-ups in total). Optimizer and `optimizer_finance_only` decided identically in 18 of 24 portfolios.

The ablation is informative. Ablation decision under v2: **NO-GO**.

| Comparator | role | mean dJ(r=0.36) (INR) | 95% CI dJ | mean dJ(r=0.24) | mean dJ(r=0.6) | E3 share | mean dSF (days) | 95% CI dSF | E1 | E2 | E3 | L1 | Pass |
|---|---|---:|---:|---:|---:|---:|---:|---:|:-:|:-:|:-:|:-:|:-:|
| largest_first | guard | -90,278 | [-183,713, -19,305] | -43,029 | -184,777 | 88% | -6.12 | [-9.67, -3.04] | yes | yes | yes | yes | PASS |
| earliest_due_first | guard | -194,053 | [-396,759, -43,682] | -55,236 | -471,688 | 79% | -18.20 | [-24.48, -12.15] | yes | yes | yes | yes | PASS |
| highest_delay_risk_first | guard | -49,870 | [-124,461, +5,340] | -26,236 | -97,139 | 67% | -4.75 | [-7.34, -2.34] | no | yes | no | yes | FAIL |
| cash_threshold | guard | -103,340 | [-229,155, -10,204] | -26,355 | -257,310 | 79% | -8.99 | [-13.41, -5.08] | yes | yes | yes | yes | PASS |
| follow_up_plus_largest_first | guard | -417,032 | [-577,215, -284,662] | -378,500 | -494,097 | 100% | -5.19 | [-9.09, -1.71] | yes | yes | yes | yes | PASS |
| finance_all_feasible | over-financing | -1,301,257 | [-1,723,004, -906,083] | -1,345,098 | -1,213,574 | 100% | +8.80 | [+6.44, +11.10] | yes | yes | yes | n/a | PASS |
| treds_all_feasible | over-financing | -653,702 | [-932,964, -407,050] | -675,406 | -610,294 | 92% | +4.67 | [+1.30, +7.63] | yes | yes | yes | n/a | PASS |

## v1-style reference (not a v2 criterion)

The v1 shortfall-day and cost criteria applied to the same pairs, for comparison with the v1 result. v1-style outcome on these pairs: **NO-GO**.

| Comparator | mean dSF (days) | 95% CI dSF | mean dCost (INR) | 95% CI dCost | Cost change | G1 | G2 | G3 (share) | Pass |
|---|---:|---:|---:|---:|---:|:-:|:-:|:-:|:-:|
| largest_first | -6.20 | [-9.72, -3.14] | +85,127 | [+17,583, +160,705] | +28.5% | yes | yes (a) | no (71%) | FAIL |
| earliest_due_first | -18.28 | [-24.58, -12.21] | +256,056 | [+139,503, +397,815] | +200.4% | yes | yes (a) | yes (92%) | PASS |
| highest_delay_risk_first | -4.83 | [-7.39, -2.40] | +54,690 | [-1,165, +113,694] | +16.6% | yes | yes (a) | no (67%) | FAIL |
| cash_threshold | -9.06 | [-13.49, -5.15] | +161,274 | [+70,547, +273,953] | +72.5% | yes | yes (a) | yes (83%) | PASS |
| follow_up_plus_largest_first | -5.26 | [-9.19, -1.78] | -267,779 | [-353,849, -186,230] | -41.1% | yes | yes (a) (b) | no (62%) | FAIL |
| finance_all_feasible | +8.73 | [+6.38, +11.01] | -1,399,123 | [-1,865,377, -969,799] | -78.5% | no | yes (b) | no (12%) | FAIL |
| treds_all_feasible | +4.59 | [+1.22, +7.55] | -685,157 | [-1,000,384, -405,051] | -64.1% | no | yes (b) | no (21%) | FAIL |


## Policy summary (main run, all pairs)

| Policy | mean SF days | p50 | p90 | share with SF | mean SF amount-days | mean min cash | mean financing cost | mean follow-up cost | mean total cost | mean unnecessary financing (amount / cost) | mean liquidity gained | mean stability |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| wait | 42.33 | 42.0 | 85.0 | 85.7% | 825,232,382 | -8,505,756 | 0 | 0 | 0 | 0 / 0 | 0 | 1.00 |
| follow_up_all | 35.91 | 26.0 | 85.0 | 77.7% | 654,400,571 | -4,264,960 | 0 | 462,500 | 462,500 | 0 / 0 | 4,240,796 | 1.00 |
| largest_first | 22.27 | 21.0 | 52.0 | 78.9% | 381,684,748 | -3,755,451 | 298,716 | 0 | 298,716 | 1,524,575 / 20,144 | 4,750,305 | 0.75 |
| earliest_due_first | 34.35 | 36.0 | 68.0 | 83.5% | 660,203,921 | -7,939,680 | 127,787 | 0 | 127,787 | 1,406,690 / 7,855 | 566,076 | 0.78 |
| highest_delay_risk_first | 20.90 | 22.0 | 45.0 | 76.6% | 309,855,737 | -2,035,695 | 329,153 | 0 | 329,153 | 1,378,580 / 23,879 | 6,470,061 | 0.77 |
| cash_threshold | 25.13 | 24.0 | 56.0 | 78.9% | 472,131,692 | -4,642,189 | 222,570 | 0 | 222,570 | 1,332,106 / 16,529 | 3,863,566 | 0.76 |
| follow_up_plus_largest_first | 21.34 | 19.0 | 52.0 | 76.8% | 355,170,122 | -1,751,897 | 197,122 | 454,500 | 651,622 | 46,664 / 863 | 6,753,859 | 0.99 |
| finance_all_feasible | 7.34 | 5.0 | 19.0 | 55.7% | 104,617,975 | 9,502,071 | 1,782,966 | 0 | 1,782,966 | 115,526,923 / 1,480,468 | 18,007,827 | 1.00 |
| treds_all_feasible | 11.48 | 12.0 | 25.0 | 62.4% | 171,951,595 | 5,523,127 | 1,069,000 | 0 | 1,069,000 | 70,170,389 / 800,203 | 14,028,883 | 1.00 |
| optimizer | 16.07 | 16.0 | 31.0 | 77.0% | 233,252,779 | -45,990 | 334,802 | 49,042 | 383,843 | 5,794,807 / 61,692 | 8,459,766 | 0.72 |
| optimizer_finance_only | 16.15 | 16.0 | 31.0 | 77.1% | 237,968,409 | -435,942 | 350,186 | 0 | 350,186 | 6,167,745 / 67,049 | 8,069,814 | 0.70 |

Amounts are INR. SF = cash-shortfall days (closing balance below the buffer).

## Calibration (held-out seeds)

- Portfolios: 20261115 (100), 20261116 (250), 20261117 (500), 20261118 (1000); 50 realizations each, buyer shocks on.
- Best comparator mean SF: 11.840 days; tolerance +0.25 days.
- Selection: lowest mean J(r=0.36) among configs non-inferior on shortfall days.

| q | penalty rate /yr | mean SF days | mean total cost (INR) | mean J(r=0.36) (INR) | non-inferior | selected |
|---:|---:|---:|---:|---:|:-:|:-:|
| 0.5 | 0.36 | 17.880 | 174,660 | 363,943 | no |  |
| 0.5 | 1.0 | 15.265 | 232,305 | 390,189 | no |  |
| 0.5 | 4.0 | 12.275 | 258,473 | 383,016 | no |  |
| 0.5 | 16.0 | 12.225 | 258,803 | 382,921 | no |  |
| 0.75 | 0.36 | 8.245 | 184,094 | 278,676 | yes | **yes** |
| 0.75 | 1.0 | 4.765 | 342,055 | 401,951 | yes |  |
| 0.75 | 4.0 | 3.970 | 409,381 | 462,807 | yes |  |
| 0.75 | 16.0 | 3.600 | 428,845 | 479,011 | yes |  |
| 0.9 | 0.36 | 4.660 | 418,887 | 483,873 | yes |  |
| 0.9 | 1.0 | 3.230 | 561,458 | 608,795 | yes |  |
| 0.9 | 4.0 | 3.090 | 686,616 | 729,236 | yes |  |
| 0.9 | 16.0 | 3.050 | 740,585 | 782,430 | yes |  |

| Comparator (calibration) | mean SF days | mean total cost (INR) | mean J(r=0.36) (INR) |
|---|---:|---:|---:|
| largest_first | 13.985 | 137,500 | 292,169 |
| earliest_due_first | 20.165 | 70,841 | 323,272 |
| highest_delay_risk_first | 11.840 | 171,463 | 303,507 |
| cash_threshold | 14.685 | 128,274 | 290,974 |
| follow_up_plus_largest_first | 11.880 | 521,435 | 656,028 |
| finance_all_feasible | 3.000 | 1,716,188 | 1,764,031 |
| treds_all_feasible | 4.030 | 965,806 | 1,026,493 |

## Sensitivity to unmodeled delay shocks (reported, not a criterion)

Decisions unchanged; every payment shifted by the shock; buyer shocks off; first 30 realization seeds per portfolio.

| Shock (days) | Policy | mean SF days | share with SF | mean min cash (INR) |
|---:|---|---:|---:|---:|
| 0 | wait | 37.12 | 81.1% | -4,971,467 |
| 0 | follow_up_all | 31.99 | 73.5% | -1,396,813 |
| 0 | largest_first | 18.50 | 74.4% | -888,625 |
| 0 | earliest_due_first | 30.08 | 79.2% | -4,545,785 |
| 0 | highest_delay_risk_first | 16.94 | 73.8% | 803,459 |
| 0 | cash_threshold | 21.10 | 74.4% | -1,635,752 |
| 0 | follow_up_plus_largest_first | 17.82 | 72.4% | 807,328 |
| 0 | finance_all_feasible | 7.00 | 55.4% | 10,133,156 |
| 0 | treds_all_feasible | 10.54 | 61.1% | 6,678,021 |
| 0 | optimizer | 13.00 | 72.4% | 2,497,660 |
| 0 | optimizer_finance_only | 13.10 | 72.5% | 2,068,024 |
| 7 | wait | 60.75 | 93.5% | -18,059,844 |
| 7 | follow_up_all | 45.47 | 88.3% | -10,539,986 |
| 7 | largest_first | 35.04 | 92.9% | -10,431,432 |
| 7 | earliest_due_first | 49.59 | 93.5% | -17,147,472 |
| 7 | highest_delay_risk_first | 33.43 | 90.8% | -8,766,869 |
| 7 | cash_threshold | 39.84 | 92.9% | -11,917,498 |
| 7 | follow_up_plus_largest_first | 29.69 | 88.3% | -6,449,341 |
| 7 | finance_all_feasible | 8.54 | 57.6% | 8,417,426 |
| 7 | treds_all_feasible | 13.63 | 64.4% | 3,476,155 |
| 7 | optimizer | 26.60 | 91.9% | -5,308,528 |
| 7 | optimizer_finance_only | 26.91 | 92.2% | -5,849,763 |
| 15 | wait | 80.37 | 100.0% | -34,750,391 |
| 15 | follow_up_all | 67.73 | 94.2% | -25,210,657 |
| 15 | largest_first | 65.61 | 100.0% | -25,480,160 |
| 15 | earliest_due_first | 73.47 | 100.0% | -33,489,876 |
| 15 | highest_delay_risk_first | 63.55 | 100.0% | -24,216,038 |
| 15 | cash_threshold | 71.55 | 100.0% | -27,511,327 |
| 15 | follow_up_plus_largest_first | 57.32 | 94.2% | -19,909,694 |
| 15 | finance_all_feasible | 10.46 | 58.8% | 5,404,890 |
| 15 | treds_all_feasible | 19.09 | 79.3% | -2,682,871 |
| 15 | optimizer | 57.84 | 98.8% | -19,202,627 |
| 15 | optimizer_finance_only | 58.77 | 100.0% | -19,791,176 |
| 30 | wait | 87.33 | 100.0% | -65,668,841 |
| 30 | follow_up_all | 86.36 | 100.0% | -55,774,039 |
| 30 | largest_first | 81.76 | 100.0% | -53,626,643 |
| 30 | earliest_due_first | 81.87 | 100.0% | -63,113,927 |
| 30 | highest_delay_risk_first | 82.00 | 100.0% | -52,032,942 |
| 30 | cash_threshold | 84.20 | 100.0% | -56,402,353 |
| 30 | follow_up_plus_largest_first | 83.26 | 100.0% | -48,661,556 |
| 30 | finance_all_feasible | 13.83 | 75.1% | -1,960,242 |
| 30 | treds_all_feasible | 30.35 | 92.8% | -16,381,541 |
| 30 | optimizer | 79.54 | 100.0% | -45,153,867 |
| 30 | optimizer_finance_only | 79.41 | 100.0% | -45,614,204 |

## Optimizer runtime by portfolio size

| Invoices | mean seconds per decision |
|---:|---:|
| 100 | 0.015 |
| 250 | 0.022 |
| 500 | 0.076 |
| 1000 | 0.408 |

## Elapsed time per phase

| Phase | seconds |
|---|---:|
| calibration | 21.3 |
| decisions | 6.9 |
| main_run | 81.9 |
| stability | 15.1 |
| sensitivity | 98.2 |
| bootstrap | 1.7 |
| total | 225.4 |

## Limitations

- Synthetic data only: realizations are drawn from the same distribution family as the planning model. Unmodeled buyer shocks and the extra-shock sensitivity are the only mitigations.
- Static decisions: every action is taken on day 0; no re-decisions during the 13 weeks.
- No real data: no real payment histories, financing terms or MSME cash books were used.
- No commits at run time: the run is identified by the protocol SHA-256, source SHA-256 and the dirty working-tree flag rather than a clean commit.
- The percentile bootstrap over a small number of portfolio clusters can under-cover; E3 is the robustness guard.
- The shortfall price is an assumption, not a measured rate; E2 checks the conclusion at 0.24 and 0.6 a year.

## Full configuration

```
portfolio_sizes = [100, 250, 500, 1000]
portfolios_per_size = 6
realizations = 100
sensitivity_realizations = 30
sensitivity_shocks = [7, 15, 30]
seed = 20261215
calibration_seed = 20261115
calibration_realizations = 50
risk_quantile_grid = [0.5, 0.75, 0.9]
penalty_rate_grid = [0.36, 1.0, 4.0, 16.0]
buyer_shock_probability = 0.1
buyer_shock_days = [7, 30]
bootstrap_resamples = 5000
protocol_version = v2
comparators = ['largest_first', 'earliest_due_first', 'highest_delay_risk_first', 'cash_threshold', 'follow_up_plus_largest_first', 'finance_all_feasible', 'treds_all_feasible']
follow_up_success_range = [0.4, 0.95]
```

## Run history

- 20261201T014621Z: `python experiments/run_implementation_gate.py --protocol v2 --write-decision-doc --out-dir <local-scratch>/v2-official` (local output path redacted) -> NO-GO (runtime 225 s, protocol SHA-256 `d3e7ac3fc2c0ab9af5d2421bfd551337bd05caf7605f303dbb6ec388c19f16c2`, source SHA-256 `9b6a3c4a10cb899f82bc4cd17e605ce0e826f5886980c26e669f81e3d6a2f64a`).

## Analyst notes (hand-written after the official run; not generated, not criteria)

These notes interpret the tables above. They change nothing in the pre-registered decision, which stands as **NO-GO**. No parameter, criterion or optimizer change was made after the run.

1. **Where v2 passes and fails.** The optimizer has lower total economic cost J than 4 of 7 comparators, with every criterion met:
   - both over-financing policies (`finance_all_feasible`: J lower by about INR 1.27M per realization; `treds_all_feasible`: about INR 0.62M lower);
   - `follow_up_plus_largest_first`;
   - `earliest_due_first`.

   Against `largest_first`, `highest_delay_risk_first` and `cash_threshold`, the point estimate of dJ at r = 0.36 favours the optimizer, but the bootstrap CI crosses zero. Against the last two it also loses at r = 0.24 (dJ +4.3k and +4.2k), and it wins in only 54% and 71% of portfolios. In short, the optimizer is clearly better than naive over-financing, but it is **not shown** to be cheaper in total than simple gap-sized financing baselines.
2. **Follow-up planning hurts the optimizer on this protocol.**
   - This time follow-up was exercised: 6 of 24 portfolios, 1,177 follow-ups, mean follow-up cost about INR 49k per realization.
   - The finance-only ablation does better than the optimizer against every comparator, and passes 6 of 7 (it fails only `highest_delay_risk_first`: E1 CI upper +5.3k, E3 67%).
   - A likely mechanism is in `policies.py` (follow-up pass, around line 465). Follow-ups are accepted by a per-invoice value test even when no breach depends on them, and they are never pruned. This was noted in the v0.2.0 code review (n10).
   - This is a hypothesis for a v3 protocol, not something this gate tested.
3. **The v1 GO does not replicate on fresh seeds.**
   - Applying the v1 criteria to these v2 pairs gives NO-GO. G3 (consistency) fails against `largest_first` (71%) and `highest_delay_risk_first` (67%), and both over-financing comparators fail G1, as intended.
   - The setup differs from v1 (new seeds, a wider follow-up range, and calibration at rate 0.36), so this is not a pure replication. It does show that the v1 GO was fragile.
4. **Calibration chose the lowest penalty rate (0.36/yr)**, aligned with the evaluation price, with q = 0.75. The optimizer's shortfall days (16.1 mean) remain below every gap-filling baseline (20.9 for `highest_delay_risk_first`, 21.3–34.4 for the others). Its total action cost (INR 384k mean) is above `largest_first` (INR 299k), `cash_threshold` (INR 223k) and `highest_delay_risk_first` (INR 329k) but well below `follow_up_plus_largest_first` (INR 652k).
5. **Practical reading.** As a liquidity tool the optimizer reliably reduces shortfall days. As a cost-efficient one, it beats over-financing and the follow-up-heavy hybrid, but not reliably the simple financing baselines.

**Next steps (each needs a new pre-registered protocol):**
- restrict or prune follow-ups (re-test the finance-only variant, which looked stronger here, as the primary policy);
- test whether re-deciding weekly closes the gap with the simple baselines;
- validate on real data.
