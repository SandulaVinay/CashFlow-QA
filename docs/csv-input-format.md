# CSV Input Format

The decision lab accepts four CSV files (UTF-8, with or without a byte-order mark). They are parsed by
`src/decision_lab/ingest.py` and used by `experiments/run_decision_lab.py` and `POST /compare-csv`.
The files in `examples/` are **synthetic** (invented buyers and amounts) and show every feature below.

```
python experiments/run_decision_lab.py                    # uses examples/*.csv
python experiments/run_decision_lab.py --receivables r.csv --obligations o.csv --financing f.csv --settings s.csv
```

## General rules

- Dates must be ISO `YYYY-MM-DD`. `31/12/2026` is rejected.
- Amounts may use Indian or Western grouping and a currency prefix: `1,00,000`, `100000`, `INR 5,000` and
  `₹2,50,000` all parse. Quote values that contain commas.
- Booleans accept `true/false`, `yes/no`, `1/0` (case-insensitive).
- Numbers must be finite: `nan`, `inf` and `-inf` are rejected with a row error.
- Rates are fractions, not percentages: `annual_rate`, `fee_rate`, `advance_rate` and `historical_late_rate`
  above 1 are rejected with a hint (write `0.11` for 11%).
- Missing required columns are an error. All row errors across all four files are collected and reported
  together, each with the file name and 1-based data row number, for example
  `receivables.csv row 7: due_date '31/12/2026' is not ISO YYYY-MM-DD`. The API returns them as HTTP 400.

## receivables.csv

One row per invoice: both settled history and currently open invoices.

| Column | Required | Type | Notes |
|---|:-:|---|---|
| invoice_id | yes | text | unique (duplicates are a row error; the JSON API returns HTTP 400 `Duplicate invoice_id`) |
| buyer_id | yes | text | history is grouped by buyer |
| invoice_date | yes | date | |
| due_date | yes | date | must not be before invoice_date |
| amount | yes | amount | > 0 |
| eligible_for_treds | no | bool | default true |
| actual_payment_date | no | date | blank for unpaid invoices |
| historical_avg_delay_days | no | number | overrides the derived value for this open invoice |
| historical_delay_std_days | no | number | overrides the derived value |
| historical_late_rate | no | 0-1 | overrides the derived value |
| history_invoice_count | no | integer | overrides the derived count (used for "Insufficient evidence") |

### History versus open rows (leakage rule)

- A row is **history** if `actual_payment_date` is set **and** on or before `as_of_date`.
- A row is **open** if `invoice_date <= as_of_date` and the payment date is blank or after `as_of_date`.
  A payment date after `as_of_date` is ignored with the warning "payment date after as_of_date ignored to
  prevent leakage": the invoice stays open and its future payment never informs the decision.
- Rows with `invoice_date > as_of_date` are skipped with a warning.

### Buyer history derivation (history rows only)

For each buyer: `delay = max(0, actual_payment_date - due_date)` in days.

- `historical_late_rate` = share of history rows with delay > 0
- `historical_avg_delay_days` = mean delay over **late** rows only (the conditional mean used by the
  synthetic payment-timing model)
- `historical_delay_std_days` = population standard deviation over late rows (0 if fewer than 2)
- `history_invoice_count` = number of history rows

Buyers with no history get the pooled history of all buyers with `history_invoice_count = 0`. If there is no
history at all, the defaults are late rate 0.5, average delay 15 days, sd 10 days, count 0, with a warning.
Explicit history columns on an open row override the derived values for that row.

Known bias: only settled invoices count as history. Invoices that are already overdue and still unpaid on
`as_of_date` are late by definition but are not in the history, so the derived late rate and delays can be
too optimistic for buyers with many open overdue invoices. Override the history columns when you know better.

Explanations start with "Insufficient evidence:" when the buyer has fewer than 5 settled invoices
(`MIN_HISTORY_INVOICES`) or no recorded history.

## obligations.csv

| Column | Required | Type |
|---|:-:|---|
| date | yes | date |
| category | yes | text (e.g. Payroll, Supplier, Tax, Rent, Loan/EMI) |
| amount | yes | amount > 0 |

Obligations dated **before** `as_of_date` are treated as overdue payables due on day 0, with a warning that
gives their count and total. Obligations after `as_of_date + horizon_days` are ignored with a warning.

## financing.csv

| Column | Required | Type | Notes |
|---|:-:|---|---|
| source | yes | `TReDS`, `OD` or `OTHER` | one row per source |
| annual_rate | yes | fraction 0-1 | 0.12 = 12% a year |
| fee_rate | yes | fraction 0-1 | share of the invoice amount |
| advance_rate | yes | decimal in (0, 1] | |
| max_amount | yes | amount | per-invoice cap on the advance |
| facility_limit | no | amount | portfolio-wide cap on total advances from this source |

See `docs/financing-model-assumptions.md` for how each source is modeled.

## settings.csv

`key,value` rows.

| Key | Required | Default |
|---|:-:|---|
| as_of_date | yes | |
| opening_cash | yes | |
| minimum_cash_buffer | yes | |
| horizon_days | no | 91 |
| follow_up_acceleration_days | no | 10 |
| follow_up_success_probability | no | 1.0 |
| follow_up_cost_per_invoice | no | 0 |
| payment_delay_shock_days | no | 0 |
| seed | no | 42 (used only for the simulated realization, never by policies) |

## Example (`examples/`)

- `receivables.csv`: 36 rows across 6 buyers. 21 settled history rows (BUYER-A to BUYER-E) and 15 open
  invoices. BUYER-F has no history (pooled history, count 0). BUYER-D and BUYER-E have fewer than 5 settled
  invoices (insufficient evidence). `O-109` is not TReDS-eligible, `O-106` is overdue (not TReDS-feasible),
  and `O-115` carries a payment date after `as_of_date` that is ignored.
- `obligations.csv`: 13 weeks of payroll, supplier, tax, rent and EMI payments.
- `financing.csv`: TReDS (11%, advance 98%) and an OD line (14%, advance 85%) with a facility limit of
  INR 20,00,000.
- `settings.csv`: as of 2026-10-01, opening cash INR 15,00,000, buffer INR 10,00,000, follow-up success 0.6
  at INR 1,500 per invoice.

Note on follow-up: the registered optimizer plans with risk quantile 0.75 and assumes a follow-up succeeds
only when `follow_up_success_probability >= 0.75` (see `docs/financing-model-assumptions.md`). With the
example's 0.6 it plans no follow-ups, and the evidence table's planning-view Follow-up row shows cost but no
receivables accelerated. This is the same situation as in the implementation gate.
