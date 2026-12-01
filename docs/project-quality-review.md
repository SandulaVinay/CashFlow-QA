# Project Quality Review: MSME Receivables Decision Lab v0.2.0

> Manager sign-off for branch `feat/decision-lab-completion`, reviewed 2026-12-01. The work is uncommitted on
> top of `51dc514` (head of PR #7, `feat/historical-data-model-training`, which stacks on PRs #5 and #4).
> Nothing has been committed or pushed. The user decides on commits.

## Verdict: READY WITH CAVEATS

The branch meets all nine items of the definition of done in `docs/completion-plan.md`, and it meets the
research conclusion's implementation gate procedurally. A fresh install following the README works on
Windows. The suite passes (154 tests). An independent re-run of the official gate command reproduced the GO
and its key numbers.

The caveats concern what the GO means, not whether the software works:

1. The GO shows **fewer cash-shortfall days**, not cost efficiency. The optimizer cost more than four of the
   five baselines (+63% to +316% total action cost). The pre-registered criteria do not bound cost, and a
   post-hoc check found that naive "finance every feasible invoice" policies also pass them.
2. **Follow-up planning was never exercised.** By construction of the protocol, the generator's follow-up
   success probability, U(0.3, 0.7), lies below both upper planning quantiles (0.75 and 0.9). Follow-ups could
   only have been planned if calibration had chosen q = 0.5.
3. All evidence is **synthetic**, and the realizations come from the same model family the policies plan
   with.

These caveats are stated plainly in the README, the roadmap, the result doc and `docs/mvp-experiment.md`.
They are a reason to run a protocol v2, not a reason to hold the PR.

## Team process

| Role | What it produced |
|---|---|
| Planner | `docs/completion-plan.md` v1: verified gaps (10 plus N1-N6), work packages WP0-WP8 and the 9-item definition of done. |
| Plan reviewer | Plan v2 (changes R1-R13): dropped gold-plating, replaced commits with protocol and source SHA-256 records, added the runtime guard, kept the CI matrix, added statistical notes. Confirmed that no spec item was missing. |
| Developer | WP0-WP8: four-action financing model (financing-terms-v2), nine policies including optimizer v2 and the finance-only ablation, evaluation, the gate and its CLI, evidence and counterfactuals, grounded explanations, CSV ingestion with CLI and API, docs and examples. Wrote the protocol before the official run, then ran the gate (GO). |
| Tester | Re-derived the financial hand calculations and found 11 bugs, including explanation crashes on numeric ids, per-invoice explanation cost, an LLM-grounding bypass, ingestion gaps, optimizer defaults that did not match the calibrated config, line-ending-dependent fingerprints and an overstated ablation statement. All were fixed, with regression tests (`tests/test_tester_edge_cases.py`, `tests/test_review_fixes.py`). The gate was re-run with identical numbers. |
| Code reviewer | Verified the core logic and the gate implementation. Main finding M1: the GO criteria do not bound cost. Its post-hoc check on non-gate seeds showed that finance-everything policies pass. Fixes: NaN/inf rejection, a pure calibration-selection function, an automatic cost caveat in the rendered GO, and preservation of history and analyst notes when the result doc is rewritten (`tests/test_code_review_fixes.py`). Gate re-run: identical numbers. A follow-up ablation was uninformative (success probabilities 0.33-0.66 < q = 0.75). |
| Manager (this review) | Independent end-to-end check in a fresh venv, an independent official gate re-run, the DoD audit, documentation coherence fixes (listed below) and this sign-off. |

## Definition-of-done scorecard

| # | Item | Verdict | Evidence |
|---|---|---|---|
| 1 | Environment: `pip install -e ".[test]"`, `pytest -q` on Windows and Ubuntu, `tzdata` declared | **Met** (Ubuntu not yet executed) | Fresh venv (Python 3.12.10, Windows 10): install succeeded and pulled `tzdata`; 154 passed in 13.5 s. `pyproject.toml` and `requirements.txt` declare `tzdata>=2024.1`. CI matrix `[ubuntu-latest, windows-latest]`, Python 3.11. The Ubuntu leg runs only once the branch is pushed. |
| 2 | Four-way engine with documented semantics, facility limits, one shared cash-flow function | **Met** | `simulator.action_effect` / `action_cash_flows` are used by `simulate`, by every planner in `policies.py` and (through `simulate`) by evidence and evaluation. TReDS uses the due-day tenor without recourse, with the residual on the due day. OD uses the realized tenor with recourse. Follow-up is floored at the due date, probabilistic, with a day-0 cost. `facility_limit` is validated. Hand calculations are re-verified by the tester and enforced in `tests/test_simulator.py` and `tests/test_financing_model.py`. |
| 3 | Policies registered (2 references, 5 baselines, optimizer v2 and ablation) | **Met** | `POLICIES` has all nine. `cash_threshold` is a distinct 30-day reactive rule; it equals `largest_first` on the seed-42 demo only, which is explained in the validation report. Optimizer runtime at 1,000 invoices is 0.30 s per decision. |
| 4 | Evidence table and per-invoice counterfactuals | **Met** | `evidence.py`; columns: cost, minimum cash, shortfall days, receivables accelerated and skip reasons. Seen in the CLI, the API (`action_evidence_table`, `invoice_counterfactuals`) and `report.md`. |
| 5 | Evaluation metrics on paired realizations | **Met** | `evaluation.py` and the gate summary: shortfall days and amount-days, minimum cash, financing, follow-up and total cost, unnecessary financing, liquidity gained, stability, and shock sensitivity (0/7/15/30 days). |
| 6 | Gate: protocol on disk first; one command writes the result with decision, protocol SHA, commit and dirty flag; NO-GO valid | **Met** | Protocol SHA-256 `0e146e53...` and source SHA-256 `473a3041...` recomputed today and identical to the result doc, so neither the protocol nor the code changed after the recorded run. The CLI refuses `--write-decision-doc` without the protocol or with a non-official config. GO, NO-GO and INVALID are all implemented. "Written before the run" rests on the protocol's own pre-run record, because nothing was committed. |
| 7 | Explanations: grounded templates, "Insufficient evidence", rejection of LLM output with ungrounded numbers, no SDK | **Met** (one known edge case) | `explain.py` with a strict tokenizer (scale words, glued digits, e-notation) and a number-free fallback. "Insufficient evidence" appears for buyers with fewer than 5 settled invoices (seen for BUYER-E and BUYER-F in the example run). No LLM SDK in the dependencies. Edge case: a number that equals a digit-bearing id string is stripped before checking, so it is not flagged (follow-up F5). |
| 8 | CSV ingestion: four files, leakage-safe history, CLI, API routes, examples | **Met** | `ingest.py`, `experiments/run_decision_lab.py`, `POST /evidence` and `POST /compare-csv`, and `examples/*.csv`. A future payment date is ignored with a warning (row 36). Bad input returns HTTP 400 with every row error. Open overdue invoices are not counted in buyer history (documented bias). |
| 9 | Docs updated; no superiority claim unless GO | **Met** (after this review's fixes) | README, architecture, roadmap, validation report, financing assumptions, CSV format, protocol and result agree on version 0.2.0, `decision-lab-v3`, the nine policy names, the five routes, the commands and the gate numbers. Every mention of the GO states the cost caveat and that it is synthetic only. |

### Research conclusion, section 13 ("Implementation gate")

| Element | Verdict | Evidence |
|---|---|---|
| 100-1,000 synthetic invoices | **Met** | Portfolio sizes 100, 250, 500 and 1,000; 6 portfolios each. |
| Realistic payment-delay distributions | **Partially met** | Zero-inflated clipped-normal delays with per-buyer late rates and concentration, plus unmodeled buyer shocks. They are heuristic and not calibrated to real data, and they come from the same family the planner uses. |
| 13-week cash schedule | **Met** | Horizon of 91 days; payroll, supplier, tax and EMI/rent schedules. |
| TReDS/OD financing assumptions | **Met** | financing-terms-v2; OD facility limit of 15-35% of receivables. |
| Four simple baseline policies | **Met** (exceeded) | Five comparators in `GATE_COMPARATORS`, plus two references. |
| One transparent optimization policy | **Met** | Optimizer v2: a deficit-targeted greedy with a returned trace. It is a heuristic with no optimality guarantee, and the docs say so. |
| 100+ simulated delay scenarios | **Met** | 100 paired realizations per portfolio (2,400 units); 50 per calibration portfolio. |
| Stop if no measurable improvement | **Met procedurally** | A pre-registered GO/NO-GO rule was applied and gave GO on shortfall days. "Improvement" was defined without a cost bound, so the GO does not establish a better cost/liquidity trade-off (caveat 1). |

## Quality metrics

| Metric | Value |
|---|---|
| Tests | 154 passed (baseline before this branch: 33); 13 test files |
| Fresh install (README, new venv, Python 3.12.10, Windows) | Succeeded. `pytest -q`, `run_mvp.py`, `run_decision_lab.py` (default and explicit-path forms), `run_implementation_gate.py --quick` (1.5 s), the legacy `run_benchmark.py`, `analyze_benchmark.py` and `run_objective_comparison.py` smoke runs, and `uvicorn api.main:app` (`/health` 200, `/docs` 200) all worked. |
| API route functions called directly | `health`, `generate_demo_endpoint`, `compare`, `evidence` and `compare_csv` all returned the expected keys. An unknown policy and a malformed CSV returned HTTP 400. |
| Seed-42 demo | Output identical to the table in `docs/calculation-validation-report.md`. |
| Official gate runtime | 182 s recorded (calibration 10 s, main run 69 s, sensitivity 84 s); 156 s in the manager re-run. Both are well under the 10-minute guard. |
| Independent gate reproduction | The official command (without `--write-decision-doc`) was re-run in the fresh venv: **GO**, ablation GO, total 156 s. Every criteria, policy-summary, calibration and sensitivity row is identical to `docs/implementation-gate-result.md`; only the optimizer runtime per decision differs (0.21 s against 0.30 s at 1,000 invoices). |
| Fingerprints | Protocol `0e146e53...` and source `473a3041...` match the result doc. |
| Hygiene | No local machine paths in tracked docs. `reports/` is git-ignored and removed after the review. No new dependencies. |

## Gate outcome, stated plainly

**GO** under protocol v1, on 24 synthetic portfolios with 2,400 paired units.

- V0: WAIT was short in 82.3% of pairs.
- The calibrated optimizer (q = 0.75, rate 1.0) had fewer shortfall days than every comparator: mean dSF from
  -8.1 to -21.8 days, with every 95% CI below zero. G1, G2(a) and G3 passed against all five comparators.
- **Cost:** the optimizer was more expensive than `largest_first` (+63%), `earliest_due_first` (+316%),
  `highest_delay_risk_first` (+65%) and `cash_threshold` (+148%). It was cheaper only than
  `follow_up_plus_largest_first` (-36%). It has the largest unnecessary financing (INR 5.7 million on average,
  against 1.0-1.5 million for the baselines).
- **What it does not show:** cost efficiency. A finance-everything policy would also pass (post-hoc, non-gate
  seeds, in the result's analyst notes). It also says nothing about follow-up planning (0 follow-ups planned;
  the ablation is identical) or real-world performance.
- On the bundled CSV example, `highest_delay_risk_first` beats the optimizer on the 50-realization Monte Carlo
  (3.92 against 5.12 mean shortfall days). The optimizer is not uniformly better, and the docs do not claim
  that it is.

## Known limitations

- Synthetic data only. Planner and realizations share a model family. No real payment histories, financing
  terms or cash books.
- Static decisions on day 0. No re-decisions, deferred financing, partial-invoice financing, buyer-level TReDS
  limits or pooling.
- Optimizer v2 is a greedy heuristic with no optimality guarantee. It plans at the 75th-percentile payment
  day, which explains its extra financing.
- Follow-up is planned only when the success probability is at least q (0.75). With typical inputs (including
  `examples/settings.csv`, 0.6) the registered optimizer never follows up.
- Buyer history derived from CSV ignores open overdue invoices, which biases late rates optimistically
  (documented in `docs/csv-input-format.md`).
- No web UI, database, auth, Excel adapters or live LLM (out of scope).
- The gate result is tied to a dirty working tree on `51dc514` through SHA-256 fingerprints, not to a clean
  commit.

## Follow-ups (prioritised)

| # | Priority | Follow-up |
|---|---|---|
| F1 | High | **Gate protocol v2.** Add a cost-bounded or cost-matched criterion (for example, non-inferior shortfall at no more than X% cost, or a shortfall-per-rupee efficiency test), and add "finance every feasible invoice" and "TReDS every feasible invoice" comparators. Pre-register before running; keep v1 and its result as history. |
| F2 | High | **Exercise follow-up planning.** Under v2, include portfolios with success probability at least q, or let the optimizer plan follow-ups on expected value rather than the `p >= q` rule, so that the finance-only ablation becomes informative. |
| F3 | High | **Real-data validation.** Replay the policies on owner-approved historical extracts (Historical Data Contract v1), with a cash-ledger reconciliation, before any performance claim. |
| F4 | Medium | **Count open overdue invoices in buyer history** (censoring-aware late rate) in `ingest.py`. |
| F5 | Medium | **Grounding edge case:** do not strip a digit-bearing id when the same digits appear as a free-standing number in LLM text, or check ids only at their template positions. |
| F6 | Low | Remove the duplicated financing formulas: legacy `objective_variants` should call `action_effect`, or be retired. |
| F7 | Low | Explanation wording: "has the fewest days" when policies tie (here `optimizer` and `optimizer_finance_only`), and `₹-2,250,000` should render as `-₹2,250,000`. |
| F8 | Low | Normalise the repeated RBI FAQ URL path in the pre-existing research docs (see "Fixes in this review"). |
| F9 | Low | After committing, confirm that the source fingerprint still equals `473a3041...` and record the commit SHA in the result's run history; or re-run the official command on the clean commit. |

The fixes for F4, F5 and F7 change `src/`. They therefore change the source fingerprint and need a gate re-run
(or at least a note in the run history). That is why they are not done in this review.

## Fixes in this review

- `README.md`: added the Python version and a virtual-environment hint to the quickstart; stated that
  `r.csv` etc. are placeholders; explained that `--quick` is a smoke run whose NO-GO line is not a gate result,
  and that the official command rewrites the result doc.
- `docs/financing-model-assumptions.md`: normalised the RBI TReDS FAQ link from
  `.../scripts/FAQView.aspx/FAQView.aspx/FAQView.aspx?Id=132` to `https://www.rbi.org.in/scripts/FAQView.aspx?Id=132`.
  The repeated path segment is a copy artifact (relative-link resolution); RBI's script URLs take the form
  `/scripts/<page>.aspx?Id=N`, as the research docs' `bs_viewcontent.aspx?Id=4976` link shows. Note: the
  brief assumed the research conclusion uses the clean form, but `research/final-research-conclusion-2026-09-29.md:27`,
  `research/problem-statement.md`, `research/candidate-treds-financing-decision-intelligence.md` and
  `docs/CODEX_HANDOFF_MSME_RECEIVABLES_DECISION_LAB.md` carry the same repeated form. Those pre-existing research
  files were left unchanged (F8).
- `docs/mvp-experiment.md`: added the gate outcome with its cost and follow-up caveats under "Success gate".
- `docs/project-roadmap.md`: added gate protocol v2 as the next item in Phase 6.
- `docs/csv-input-format.md`: explained that with the example's follow-up success of 0.6 the optimizer
  (q = 0.75) plans no follow-ups, and why the evidence table's Follow-up row shows no acceleration.
- `docs/completion-plan.md`: removed machine-specific local paths (checkout and venv) before commit.
- No change to `src/`, `experiments/`, `tests/` or the protocol. The source and protocol fingerprints are
  unchanged.

## Suggested commit grouping

Intermediate commits are not guaranteed to pass the suite, because later packages depend on earlier ones and
the regression tests touch everything. Either squash-merge, or keep these commits and rely on the final one
being green.

1. `chore: declare tzdata, bump to 0.2.0, CI on ubuntu and windows, LF attributes`: `pyproject.toml`,
   `requirements.txt`, `.github/workflows/ci.yml`, `.gitignore`, `.gitattributes`, `src/decision_lab/__init__.py`.
2. `feat: four-action financing model with facility limits (financing-terms-v2)`: `src/decision_lab/models.py`,
   `behaviour.py`, `simulator.py`, `engine.py`, `objective_variants.py`, `tests/test_simulator.py`,
   `tests/test_financing_model.py`, `docs/financing-model-assumptions.md`.
3. `feat: distinct baselines, optimizer v2 and finance-only ablation`: `src/decision_lab/policies.py`,
   `tests/test_policies.py`, `experiments/run_mvp.py`, `experiments/run_benchmark.py`,
   `experiments/analyze_benchmark.py`.
4. `feat: paired evaluation and pre-registered implementation gate`: `src/decision_lab/evaluation.py`, `gate.py`,
   `data.py`, `experiments/run_implementation_gate.py`, `tests/test_evaluation.py`, `tests/test_gate.py`,
   `docs/implementation-gate-protocol.md`.
5. `feat: evidence table, grounded explanations, CSV ingestion, /evidence and /compare-csv`:
   `src/decision_lab/evidence.py`, `explain.py`, `report.py`, `ingest.py`, `api/main.py`,
   `experiments/run_decision_lab.py`, `examples/`, `tests/test_evidence_explain.py`, `tests/test_ingest.py`,
   `tests/test_api.py`, `docs/csv-input-format.md`.
6. `test: regression tests for tester and code-review findings`: `tests/test_tester_edge_cases.py`,
   `tests/test_review_fixes.py`, `tests/test_code_review_fixes.py`.
7. `docs: implementation gate result (GO with cost caveat) and documentation refresh`:
   `docs/implementation-gate-result.md`, `README.md`, `docs/architecture.md`, `docs/project-roadmap.md`,
   `docs/calculation-validation-report.md`, `docs/mvp-experiment.md`, `docs/completion-plan.md`,
   `docs/project-quality-review.md`.

## PR description draft

Base: `feat/historical-data-model-training` (PR #7). Do not push until the user decides.

```markdown
## MSME Receivables Decision Lab v0.2.0: four-action engine, optimizer v2, implementation gate

### What
- financing-terms-v2: TReDS without recourse (due-day tenor), OD/other with recourse (realized tenor),
  probabilistic follow-up (never before due, optional cost) and portfolio facility limits. One shared
  `action_effect` is used by the simulator and every planner.
- Nine policies: `wait`, `follow_up_all`, five baselines (`largest_first`, `earliest_due_first`,
  `highest_delay_risk_first`, `cash_threshold`, `follow_up_plus_largest_first`), the timing-aware `optimizer`
  (v2) and `optimizer_finance_only`.
- Paired evaluation and a pre-registered implementation gate (protocol and result in `docs/`).
- Evidence table, per-invoice counterfactuals and number-grounded explanations ("Insufficient evidence" for
  thin history; an optional LLM paraphrase is rejected if it adds numbers; no SDK).
- CSV ingestion (leakage-safe buyer history), `experiments/run_decision_lab.py`, `POST /evidence`,
  `POST /compare-csv`, and synthetic `examples/`.
- `tzdata` declared; CI on ubuntu and windows.

### Gate result: GO, with caveats
On 24 synthetic portfolios (100-1,000 invoices, 13 weeks, 100 paired realizations each), the calibrated
optimizer had fewer shortfall days than all five baselines (mean -8.1 to -21.8 days, CIs below zero).
It **cost more** than four of the five (+63% to +316%). The v1 criteria do not bound cost, and naive
finance-everything policies also pass (post-hoc check), so this is not evidence of cost efficiency.
Follow-up planning was not exercised. All data are synthetic. Protocol v2 (cost-bounded) is the next step.

### Testing
- `pytest -q`: 154 passed (Windows, fresh venv).
- Official gate re-run reproduces the recorded GO; `--quick`, `run_mvp.py`, `run_decision_lab.py` and the
  API routes were smoke-tested.

### Review trail
Planner, plan reviewer, developer, tester (11 bugs fixed), code reviewer (cost-bound finding M1) and
manager sign-off: `docs/project-quality-review.md`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

## Decisions for the user

1. Whether to commit with the suggested grouping or as one squashed commit, and when to open the PR against
   `feat/historical-data-model-training`.
2. Whether to accept a GO that rests on shortfall days only, or to treat protocol v2 (F1, F2) as a
   prerequisite before any further build-out.
3. Whether to normalise the repeated RBI URL in the pre-existing research docs (F8).
4. Whether to commit `docs/completion-plan.md` (a planning artifact, now free of local paths) or keep it out
   of the PR.
