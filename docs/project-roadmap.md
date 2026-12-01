# Project Roadmap — MSME Receivables Decision Lab

## Phase 0 — Research ✅

- Problem definition
- Existing market scan
- Commercial/open-source research
- Gap validation
- Final project direction

## Phase 1 — Product design ✅

- User journey
- Domain model
- Simulation model
- Policy definitions
- UI information architecture
- MVP success criteria

## Phase 2 — MVP simulation engine ✅ complete; implementation gate: GO (synthetic)

- Canonical Python models
- Synthetic dataset generator
- Daily cash simulator
- Payment-delay baseline
- Four actions (wait, follow-up, TReDS, OD/other) with facility limits (financing-terms-v2)
- Nine policies, including optimizer v2 and a finance-only ablation
- Cash-flow metrics and daily cash curve
- Automated regression tests
- Reproducible single-scenario experiment
- 500-scenario synthetic benchmark and failure-case analysis
- Cost-aware objective comparison using expected cash-buffer deficit amount-days

The pre-registered [implementation gate](implementation-gate-protocol.md) returned **GO** ([result](implementation-gate-result.md)): on 24 synthetic portfolios the calibrated optimizer had fewer shortfall days than all five baselines, at a higher total action cost than four of them. The criteria do not bound cost, and naive finance-everything policies also pass them (post-hoc check in the result's analyst notes), so the GO does not show cost efficiency. Follow-up planning was not exercised in that run (the ablation is uninformative). The registered optimizer uses the calibrated configuration (q 0.75, penalty rate 1.0). Earlier 500-scenario benchmark numbers are superseded by financing-terms-v2. None of these results is evidence of performance on real SMEs.

## Phase 3 — API + CSV prototype ✅ API and CSV done; web UI out of scope for this phase

- FastAPI health, demo-generation, policy-comparison, `/evidence` and `/compare-csv` routes are implemented.
- CSV upload is done: receivables (with history rows and leakage-safe history derivation), obligations, financing and settings, sent as CSV text in JSON (`docs/csv-input-format.md`), plus the `experiments/run_decision_lab.py` CLI.
- Evidence table and per-invoice counterfactuals are implemented.
- A React + Tailwind UI (receivables table, cash calendar, comparison and evidence screens) is out of scope for this phase.

## Phase 4 — Realistic datasets 🔄 initial public dataset and modeling pipeline added

- Timestamp-aware historical-data contract: invoices, partial payments, obligation versions, cash-balance snapshots, and financing-offer history.
- Event time vs recorded time and source completeness watermark.
- Rolling-origin payment-timing backtest that reports censored receivables and late-recorded payments separately.
- Public IBM Finance Factoring late-payment CSV inspected: 2,466 invoice rows and 100 pseudonymous customer IDs.
- Deterministic training script added for a late-payment classifier and days-late regressor using a chronological split.
- Post-outcome/ambiguous columns (`SettledDate`, `DaysToSettle`, `DaysLate`, `Disputed`, `PaperlessDate`, `PaperlessBill`) excluded from predictor features.
- Source CSV is not committed; the training report records its SHA-256.

### Current public-data limitation

The inspected CSV copy contains only settled invoices and no record-time timestamps, partial receipt ledger, cash balances, obligations, or financing offers. The amount range and fixed 30-day terms are constrained, and real-world provenance/license conditions have not been independently verified. An exploratory chronological holdout showed promise for the late classifier and a marginal improvement for days-late regression, but those metrics must be reproduced from the exact downloadable file before publication. This dataset validates pipeline shape, not liquidity-policy performance.

### Exit gate

Before using a model for decisions, obtain owner-approved company histories with event timestamps and record-availability timestamps; validate partial settlements, credit notes, disputes, amendments and open-invoice censoring; then replay multiple rolling origins. The current settlement-history feature assumes a receipt becomes observable on its settlement date because the sample source lacks `recorded_at`. Full daily cash-ledger reconciliation and policy replay are still pending.

## Phase 5 — Advanced payment timing

After validating the data contract and rolling baselines:
- Compare global/customer history heuristics with simple statistical baselines.
- Address open invoices and censoring; evaluate survival/time-to-event methods if appropriate.
- Evaluate uncertainty intervals and calibration.
- Only then compare more complex ML models under the same temporal splits.

## Phase 6 — Advanced decision research

- Implementation gate protocol v2: done, **NO-GO** ([protocol](implementation-gate-protocol-v2.md), [result](implementation-gate-result-v2.md)). The optimizer beats over-financing but is not shown to be cheaper than the simple gap-sized baselines; follow-up planning raised cost.
- Implementation gate protocol v3 (next): follow-up discipline (breach-linked, pruned follow-ups or the finance-only optimizer as primary), pre-registered on fresh seeds
- Optimization formulation
- Sensitivity analysis
- Portfolio constraints
- Financing-source comparisons
- Small-invoice aggregation as a scenario

## Phase 7 — AI explanation 🔄 template explanations done

- Grounded explanation over verified outputs: deterministic templates with an enforced number-grounding check and "Insufficient evidence" wording are done; an injected LLM paraphraser is supported and rejected when it adds ungrounded numbers (no live LLM).
- Natural-language query
- Traceability
- Hallucination tests

## Phase 8 — Production hardening

- Excel/database adapters with source data validation (simple CSV input exists)
- Docker Compose
- CI/CD
- Security
- Observability
- Reproducibility test from clean environment
- Documentation
- Release

## Phase 9 — Research communication

- GitHub case study
- Benchmark results
- LinkedIn build-in-public posts
- Final technical write-up
