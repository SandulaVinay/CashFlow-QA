# Financing Model Assumptions (financing-terms-v2)

> These are **modeling assumptions** for a research prototype, not contract terms of any platform,
> bank or financier. Real TReDS bids, overdraft agreements and collection practices vary. Background on
> TReDS: RBI, Trade Receivables Discounting System FAQ,
> <https://www.rbi.org.in/scripts/FAQView.aspx?Id=132>.

Implemented in `src/decision_lab/simulator.py` (`action_effect`, `action_cash_flows`, `simulate`).
The simulator and every planner (baselines, optimizer, evidence table) use the same functions, so a
plan is scored with exactly the cash flows the simulator later replays.

## Notation

| Symbol | Meaning |
|---|---|
| A | invoice amount |
| D | due day = `max(0, due_date - as_of_date)` in days (overdue and due-today invoices have D = 0) |
| r | base (WAIT) payment day: realized in evaluation, planned (expected or quantile) in planning |
| H | `horizon_days` |
| adv | advance = `min(A x advance_rate, max_amount)` |
| f | fee = `A x fee_rate` |
| c | `follow_up_cost_per_invoice` |
| accel | `follow_up_acceleration_days` |

All actions are taken on day 0. `CashFlow.amount` is never negative; the sign comes from the flow kind.

## Cash flows and metrics per action

| Action | Cash flows `(day, kind, amount)` | Metrics |
|---|---|---|
| WAIT | `(r, collection, +A)` | cost 0 |
| FOLLOW_UP | `(0, follow_up_cost, c)`. If it succeeds: `(min(r, max(D, r - accel)), collection, +A)`; otherwise `(r, collection, +A)`. | `follow_up_cost += c`. `accelerated += A` and `follow_up_invoice_count += 1` only if the new day < r. |
| FINANCE_TREDS (without recourse) | `(0, financing_inflow, +adv)`; `(0, financing_cost, disc + f)`; if A - adv > 0: `(D, residual_release, A - adv)`. **No dependency on r.** | `disc = adv x rate x max(1, D) / 365`; interest = disc; fees = f; accelerated += adv; financed += adv; residual_receivable += A - adv. |
| FINANCE_OTHER: OD or OTHER (with recourse) | `(0, financing_inflow, +adv)`; `(0, financing_cost, f)`; `(r, collection, +A)`; `(r, financing_repayment, adv)`; `(r, financing_cost, adv x rate x max(1, r) / 365)` | interest = `adv x rate x max(1, r) / 365` when r <= H. If r > H see "OD after the horizon". residual_receivable stays 0. |

Daily ledger (closing balances; shortfall metrics use closing balances):

```
closing = opening + collections + residual_release + financing_inflow
          - obligations - financing_cost - financing_repayment - follow_up_cost
```

Flows dated after H are dropped from the ledger; nothing is pulled forward into the horizon. Obligations
dated before `as_of_date` are overdue payables and are due on day 0; obligations after H are ignored.
Invoice ids must be unique (`Duplicate invoice_id: ...` otherwise).

## TReDS versus OD/OTHER

- **TReDS is modeled as factoring without recourse.** The financier/platform is paid by the buyer on the
  due date, so the discount runs over the due-day tenor `max(1, D)` and any residual (`A - adv`) is
  released to the MSME on the due day D. TReDS cost and cash timing do **not** depend on the buyer's
  actual payment day: the MSME no longer carries buyer-delay risk on a discounted invoice.
- **TReDS feasibility** (`treds_feasible`): the invoice is `eligible_for_treds`, D >= 1 (due at least one day
  after `as_of_date`; overdue or due-today invoices cannot be discounted) and a TReDS offer exists. The
  simulator rejects infeasible TReDS actions with
  `Invoice is not eligible for TReDS: {id}` or
  `Invoice is not TReDS-feasible (due date must be at least 1 day after as_of_date): {id}`.
- **OD/OTHER is modeled as borrowing with recourse.** The advance is repaid when the buyer actually pays
  (day r) and interest accrues over the realized days `max(1, r)`. A late buyer therefore makes OD more
  expensive, and the repayment removes the cash on day r.

## OD after the horizon

If r > H, the day-r collection, repayment and interest fall outside the ledger. The metrics then count the
interest accrued to the horizon (`adv x rate x H / 365`) and report `outstanding_financing_at_horizon += adv`.
Because the repayment is outside the window, **ending cash is inflated by the outstanding advance**. The
metrics therefore also report `ending_cash_net_of_outstanding_financing = ending_cash -
outstanding_financing_at_horizon`; use it when comparing ending cash across policies. Shortfall metrics inside
the horizon are unaffected.

## Facility limits

`FinancingOffer.max_amount` is the per-invoice cap on the advance. `FinancingOffer.facility_limit`
(optional) is the portfolio-wide cap on the total day-0 advances drawn from that source. `simulate`
raises `Facility limit exceeded for source={source}` when the per-source sum of advances exceeds the limit
(+1e-6 tolerance). Policies track remaining facility with `FacilityTracker`; `choose_financing` tries
TReDS (when feasible), then OD, then OTHER.

## Follow-up semantics

- A follow-up never moves payment before the due day and never later than the base day:
  new day = `min(r, max(D, r - accel))`. This matches `behaviour.realized_payment_day(follow_up=True)`,
  which reduces the delay by `accel` and floors it at zero.
- Success is probabilistic: `follow_up_succeeds` draws `u` from SHA-256 of `"{seed}:{invoice_id}:follow-up"`
  and succeeds when `u < follow_up_success_probability` (default 1.0). `simulate(follow_up_success=...)`
  can override the draw (a bool for all invoices or a dict per invoice); planners pass their assumption.
- The follow-up cost `c` is paid on day 0 whether or not the follow-up succeeds.
- The optimizer assumes follow-ups succeed only when `p >= q` (its risk quantile). With no assumed success a
  follow-up has no planned benefit, so none is planned.

## Payment timing used by policies

- Baselines plan on `expected_payment_day` (due day + late rate x clipped-normal mean delay + known shock).
- The optimizer plans on `quantile_payment_day(q)`: the q-quantile of the zero-inflated clipped-normal delay
  used by `realized_payment_day`, plus the known shock.
- Policies never read the scenario seed, realized payment days or follow-up success draws.

## Fees and benchmark settings

- Fees are 0 in `generate_benchmark_case` and `generate_gate_portfolio` (consistent with earlier benchmarks).
- The gate generator uses TReDS `advance_rate = 1.0` (no residual) and an OD `facility_limit` of 15-35% of
  receivables. See `docs/implementation-gate-protocol.md`.

## Hand calculations

See `docs/calculation-validation-report.md` (TReDS 30-day tenor with residual on day 30; OD with realized
40-day tenor; follow-up floor at the due day). They are enforced by `tests/test_simulator.py` and
`tests/test_financing_model.py`.
