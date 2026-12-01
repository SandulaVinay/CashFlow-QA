# MVP Experiment Specification

## Research question

Does a transparent liquidity-cost policy produce better outcomes than simple receivables-financing rules when payment timing is uncertain?

## Experimental setup

Each scenario contains:

- receivables;
- historical payment-behaviour summaries;
- future cash obligations;
- opening cash;
- minimum cash buffer;
- TReDS and OD financing assumptions (OD with a portfolio facility limit);
- follow-up acceleration, success probability and cost;
- a fixed random seed.

The same payment-delay realization is supplied to every policy in a comparison.

## Policies

- References: wait, follow-up-all
- Baselines: largest-first, earliest-due-first (oldest overdue first), highest-delay-risk-first,
  cash-threshold (reactive, 30-day lookahead; semantics changed in v0.2.0), follow-up-plus-largest-first
- Optimizer v2 (timing-aware, all four actions) and its finance-only ablation

## Primary metrics

1. Cash-shortfall days and shortfall amount-days
2. Minimum cash
3. Financing cost, follow-up cost and total action cost
4. Unnecessary financing (amount and cost) and liquidity gained versus WAIT
5. Amount of receivables accelerated
6. Decision stability and sensitivity to unmodeled delay shocks

## Fairness rules

- Policies cannot see realized future payment dates when selecting actions.
- Baselines plan on the expected payment schedule; the optimizer plans on a quantile of the same model.
- Actual realized payment timing is used only for final evaluation.
- The same realized payment path is used for all policies.
- Synthetic data is for engineering validation, not evidence of real-world prediction accuracy.

## Success gate

The optimizer moves forward to the web application only if repeated scenarios show a meaningful and stable trade-off improvement against simple baselines.

The threshold was pre-registered in [the implementation gate protocol](implementation-gate-protocol.md)
(V0 validity, G1 liquidity non-inferiority, G2 measurable improvement, G3 consistency, against all five
baselines) before the official run. The outcome is recorded in [the gate result](implementation-gate-result.md).

Outcome: **GO** on synthetic data, earned through fewer shortfall days only. The optimizer cost more than four
of the five baselines (+63% to +316% total action cost). The v1 criteria do not bound cost, and naive
"finance everything" policies also pass them, so the gate does not show a better cost/liquidity trade-off.
Follow-up planning was not exercised. A cost-bounded protocol v2 is the planned next test.

## Non-goals

- No live TReDS connection.
- No lender decisioning.
- No real financing transaction.
- No claim that synthetic experiments prove business performance.
