"""Reconstruct and diagnose saved benchmark trade-off cases (decision-lab-v3).

The optimizer is optimizer v2 (one deficit-targeted greedy for every portfolio
size), so there are no exact/greedy search modes any more. Financing counts
cover every financing action and source (TReDS, OD, OTHER). A TReDS-only
hindsight subset is still enumerated as an upper-bound diagnostic when a case
has at most ``HINDSIGHT_MAX_INVOICES`` TReDS-feasible invoices.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from decision_lab.behaviour import expected_payment_day  # noqa: E402
from decision_lab.data import generate_benchmark_case  # noqa: E402
from decision_lab.policies import (  # noqa: E402
    POLICIES,
    _expected_candidate_score,
    _subset_actions,
)
from decision_lab.simulator import build_realized_payment_days, simulate, treds_feasible  # noqa: E402

HINDSIGHT_MAX_INVOICES = 14
FINANCING_ACTIONS = ("FINANCE_TREDS", "FINANCE_OTHER")


def _mean(values) -> float | None:
    values = list(values)
    return statistics.fmean(values) if values else None


def _median(values) -> float | None:
    values = list(values)
    return statistics.median(values) if values else None


def _fmt(value: float | None, spec: str = ".1f") -> str:
    return "n/a" if value is None else format(value, spec)


def _share(part: int, total: int) -> str:
    return "n/a" if total == 0 else f"{part / total:.1%}"


def _total_cost(metrics) -> float:
    return metrics.financing_cost + metrics.follow_up_cost


def _hindsight(invoices, obligations, scenario, realized_days, realized_result) -> dict | None:
    eligible = [invoice for invoice in invoices if treds_feasible(invoice, scenario)]
    if len(eligible) > HINDSIGHT_MAX_INVOICES:
        return None
    best_score = _expected_candidate_score(invoices, obligations, scenario, set(), realized_days)
    best_ids: set[str] = set()
    for size in range(1, len(eligible) + 1):
        for subset in combinations(eligible, size):
            candidate_ids = {invoice.invoice_id for invoice in subset}
            score = _expected_candidate_score(invoices, obligations, scenario, candidate_ids, realized_days)
            if score < best_score:
                best_score, best_ids = score, candidate_ids
    result = simulate(
        invoices, obligations, scenario, _subset_actions(invoices, best_ids),
        "hindsight_oracle", payment_days=realized_days, include_cash_curve=False,
    )
    return {
        "score": {
            "cash_shortfall_days": best_score[0],
            "financing_cost": best_score[1],
            "financed_invoice_count": best_score[2],
        },
        "selected_invoice_ids": sorted(best_ids),
        "metrics": result.metrics.model_dump(),
        "optimizer_shortfall_gap": realized_result.metrics.cash_shortfall_days - result.metrics.cash_shortfall_days,
        "optimizer_minus_hindsight_cost": _total_cost(realized_result.metrics) - _total_cost(result.metrics),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Reconstruct and diagnose saved benchmark tradeoff cases.")
    parser.add_argument("failure_cases", type=Path)
    parser.add_argument("--output-stem", default="benchmark-failure-analysis")
    parser.add_argument("--base-seed", type=int, default=20260930)
    parser.add_argument("--scenario-count", type=int, default=500)
    args = parser.parse_args()
    if args.scenario_count < 1:
        parser.error("--scenario-count must be at least 1")

    failures = json.loads(args.failure_cases.read_text(encoding="utf-8"))
    details: list[dict] = []
    counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    lag_all: list[int] = []
    lag_financed: list[int] = []
    early_financed: list[bool] = []
    hindsight_cost_gaps: list[float] = []

    campaign_timing: Counter[str] = Counter()
    campaign_invoice_count = 0
    campaign_timing_deltas: list[int] = []
    for offset in range(args.scenario_count):
        invoices, _, scenario = generate_benchmark_case(args.base_seed + offset)
        realized_days = build_realized_payment_days(invoices, scenario)
        for invoice in invoices:
            due_day = max(0, (invoice.due_date - scenario.as_of_date).days)
            actual_day = realized_days[invoice.invoice_id]
            expected_day = expected_payment_day(invoice, scenario)
            campaign_invoice_count += 1
            campaign_timing["before_due"] += actual_day < due_day
            campaign_timing["on_due"] += actual_day == due_day
            campaign_timing["after_due"] += actual_day > due_day
            campaign_timing["earlier_than_expected"] += actual_day < expected_day
            campaign_timing_deltas.append(actual_day - expected_day)

    for failure in failures:
        seed = failure["scenario_seed"]
        invoices, obligations, scenario = generate_benchmark_case(seed)
        realized_days = build_realized_payment_days(invoices, scenario)
        expected_days = {invoice.invoice_id: expected_payment_day(invoice, scenario) for invoice in invoices}
        optimizer_actions = POLICIES["optimizer"](invoices, obligations, scenario)
        financed = {a.invoice_id: a for a in optimizer_actions if a.action in FINANCING_ACTIONS}
        follow_ups = [a.invoice_id for a in optimizer_actions if a.action == "FOLLOW_UP"]
        case_sources = Counter(
            (a.financing_source or ("TReDS" if a.action == "FINANCE_TREDS" else "OD")) for a in financed.values()
        )
        source_counts.update(case_sources)

        expected_result = simulate(
            invoices, obligations, scenario, optimizer_actions, "optimizer_expected",
            payment_days=expected_days, include_cash_curve=False,
        )
        realized_result = simulate(
            invoices, obligations, scenario, optimizer_actions, "optimizer_realized",
            payment_days=realized_days, include_cash_curve=False,
        )
        case_lags = [realized_days[key] - expected_days[key] for key in expected_days]
        financed_lags = [realized_days[key] - expected_days[key] for key in financed]
        early_financed.extend(realized_days[key] < expected_days[key] for key in financed)
        lag_all.extend(case_lags)
        lag_financed.extend(financed_lags)

        hindsight = _hindsight(invoices, obligations, scenario, realized_days, realized_result)
        if hindsight is not None:
            hindsight_cost_gaps.append(hindsight["optimizer_minus_hindsight_cost"])

        best_comparable = failure["best_baseline_cost_at_equal_or_better_shortfall"]
        optimizer_failure_cost = failure["optimizer"]["financing_cost"] + failure["optimizer"].get("follow_up_cost", 0.0)
        shortfall_regression = failure["optimizer"]["cash_shortfall_days"] > failure["best_baseline_shortfall_days"]
        avoidable_financing = (
            best_comparable is not None
            and optimizer_failure_cost > best_comparable
            and failure["baseline_metrics"]["wait"]["cash_shortfall_days"] <= failure["optimizer"]["cash_shortfall_days"]
        )
        if shortfall_regression and avoidable_financing:
            label = "both_shortfall_regression_and_costly_vs_wait"
        elif shortfall_regression:
            label = "shortfall_regression"
        elif avoidable_financing:
            label = "costly_financing_vs_wait"
        else:
            label = "costlier_than_some_comparable_baseline"
        counts[label] += 1

        details.append(
            {
                "scenario_seed": seed,
                "treds_feasible_invoice_count": sum(treds_feasible(i, scenario) for i in invoices),
                "classification": label,
                "best_baseline_shortfall_days": failure["best_baseline_shortfall_days"],
                "optimizer_financed_invoice_ids": sorted(financed),
                "optimizer_financing_sources": dict(case_sources),
                "optimizer_follow_up_invoice_ids": sorted(follow_ups),
                "expected_metrics": expected_result.metrics.model_dump(),
                "realized_metrics": realized_result.metrics.model_dump(),
                "expected_vs_realized_shortfall_days": (
                    realized_result.metrics.cash_shortfall_days - expected_result.metrics.cash_shortfall_days
                ),
                "average_realized_minus_expected_payment_days": _mean(case_lags) or 0,
                "average_financed_realized_minus_expected_payment_days": _mean(financed_lags),
                "invoice_timing": [
                    {
                        "invoice_id": invoice.invoice_id,
                        "expected_day": expected_days[invoice.invoice_id],
                        "realized_day": realized_days[invoice.invoice_id],
                        "realized_minus_expected_days": realized_days[invoice.invoice_id] - expected_days[invoice.invoice_id],
                        "action": next(a.action for a in optimizer_actions if a.invoice_id == invoice.invoice_id),
                        "amount": invoice.amount,
                    }
                    for invoice in invoices
                ],
                "best_comparable_baseline_cost": best_comparable,
                "hindsight_oracle": hindsight,
            }
        )

    timing_outcomes = Counter(
        "worse" if item["realized_metrics"]["cash_shortfall_days"] > item["expected_metrics"]["cash_shortfall_days"]
        else "better" if item["realized_metrics"]["cash_shortfall_days"] < item["expected_metrics"]["cash_shortfall_days"]
        else "same"
        for item in details
    )
    shortfall_regressions = sum(
        item["realized_metrics"]["cash_shortfall_days"] > item["best_baseline_shortfall_days"] for item in details
    )
    expected_zero_actual_shortfall = sum(
        item["expected_metrics"]["cash_shortfall_days"] == 0 and item["realized_metrics"]["cash_shortfall_days"] > 0
        for item in details
    )
    hindsight_cases = [x for x in details if x["hindsight_oracle"]]
    labels = [
        "both_shortfall_regression_and_costly_vs_wait",
        "shortfall_regression",
        "costly_financing_vs_wait",
        "costlier_than_some_comparable_baseline",
    ]
    report_lines = [
        "# Benchmark tradeoff case analysis",
        "",
        f"Source failure cases: `{args.failure_cases.name}`",
        f"Total reconstructed cases: {len(details)}",
        "",
        "## Classification",
        "",
        "Each case is assigned the first matching label below. Costs are financing plus follow-up cost.",
        "",
        "| Shortfall regression and costlier than wait | Shortfall regression | Costly financing vs wait | Costlier than another comparable baseline | Total |",
        "|---:|---:|---:|---:|---:|",
        "| " + " | ".join(str(counts[label]) for label in labels) + f" | {sum(counts.values())} |",
        "",
        "Optimizer financing actions by source across flagged cases: "
        + (", ".join(f"{source} {count}" for source, count in sorted(source_counts.items())) or "none")
        + ".",
        "",
        "## Timing and hindsight diagnostics",
        "",
    ]
    if not details:
        report_lines.append("No flagged cases: nothing to reconstruct.")
    else:
        report_lines += [
            f"Across all {len(details)} flagged cases, the average realized-minus-expected payment timing was "
            f"{_fmt(_mean(lag_all))} days per invoice (median {_fmt(_median(lag_all))}).",
            f"Across optimizer-financed invoices, it was {_fmt(_mean(lag_financed))} days (median {_fmt(_median(lag_financed))}).",
            f"Among optimizer-financed invoices in the flagged cases, {sum(early_financed)} of {len(early_financed)} "
            f"({_share(sum(early_financed), len(early_financed))}) arrived before the expected day.",
            f"A TReDS-only hindsight subset was enumerated against the realized dates for {len(hindsight_cases)} cases "
            f"(at most {HINDSIGHT_MAX_INVOICES} TReDS-feasible invoices). It is an upper-bound diagnostic, not an implementable policy.",
            f"In those cases, optimizer realized shortfall exceeded the hindsight subset in "
            f"{sum(1 for x in hindsight_cases if x['hindsight_oracle']['optimizer_shortfall_gap'] > 0)} cases; the mean "
            f"optimizer-minus-hindsight action cost was INR {_fmt(_mean(hindsight_cost_gaps), ',.0f')}.",
            "",
            f"Optimizer shortfall was worse on the realized schedule than on its expected schedule in {timing_outcomes['worse']} "
            f"flagged cases, better in {timing_outcomes['better']}, and unchanged in {timing_outcomes['same']}. In "
            f"{expected_zero_actual_shortfall} flagged cases, the expected schedule showed no shortfall but the realized run had one.",
            f"Optimizer shortfall exceeded the best baseline in {shortfall_regressions} cases.",
        ]
    report_lines += [
        "",
        f"Across the full {args.scenario_count}-scenario campaign ({campaign_invoice_count} invoices), "
        f"{campaign_timing['before_due']} payments occurred before the contractual due date, {campaign_timing['on_due']} on "
        f"the due date, and {campaign_timing['after_due']} after it. {campaign_timing['earlier_than_expected']} "
        f"({_share(campaign_timing['earlier_than_expected'], campaign_invoice_count)}) arrived before the model's expected collection day.",
        "",
        "## Limits",
        "",
        "The hindsight result is not an implementable policy and does not prove how a real MSME portfolio would perform. "
        "These cases diagnose behavior under the current synthetic assumptions; they are not calibration or validation "
        "against actual buyer payment histories.",
        "",
    ]
    output_dir = ROOT / "reports"
    output_dir.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stem = f"{args.output_stem}-{stamp}"
    report_path = output_dir / f"{stem}.md"
    data_path = output_dir / f"{stem}.json"
    report_path.write_text("\n".join(report_lines), encoding="utf-8")
    data_path.write_text(
        json.dumps(
            {
                "source_failure_cases": str(args.failure_cases),
                "case_count": len(details),
                "campaign_timing": {
                    "base_seed": args.base_seed,
                    "scenario_count": args.scenario_count,
                    "invoice_count": campaign_invoice_count,
                    "payments_before_contractual_due_date": campaign_timing["before_due"],
                    "payments_on_contractual_due_date": campaign_timing["on_due"],
                    "payments_after_contractual_due_date": campaign_timing["after_due"],
                    "payments_earlier_than_expected_day": campaign_timing["earlier_than_expected"],
                    "payment_earlier_than_expected_rate": (
                        campaign_timing["earlier_than_expected"] / campaign_invoice_count if campaign_invoice_count else None
                    ),
                    "mean_realized_minus_expected_days": _mean(campaign_timing_deltas),
                },
                "flagged_optimizer_financed_timing": {
                    "invoice_count": len(early_financed),
                    "payments_earlier_than_expected_day": sum(early_financed),
                    "rate_earlier_than_expected_day": (
                        sum(early_financed) / len(early_financed) if early_financed else None
                    ),
                    "mean_realized_minus_expected_days": _mean(lag_financed),
                    "median_realized_minus_expected_days": _median(lag_financed),
                },
                "classification_counts": dict(counts),
                "financing_actions_by_source": dict(source_counts),
                "realized_vs_expected_shortfall_outcomes": dict(timing_outcomes),
                "optimizer_expected_zero_but_realized_shortfall_cases": expected_zero_actual_shortfall,
                "shortfall_regressions": shortfall_regressions,
                "mean_all_invoice_timing_delta_days": _mean(lag_all),
                "median_all_invoice_timing_delta_days": _median(lag_all),
                "mean_financed_invoice_timing_delta_days": _mean(lag_financed),
                "median_financed_invoice_timing_delta_days": _median(lag_financed),
                "hindsight_case_count": len(hindsight_cases),
                "mean_optimizer_minus_hindsight_cost": _mean(hindsight_cost_gaps),
                "cases": details,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Report: {report_path}")
    print(f"Details: {data_path}")


if __name__ == "__main__":
    main()
