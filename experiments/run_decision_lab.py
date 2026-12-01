"""Run the decision lab on CSV inputs.

    python experiments/run_decision_lab.py                      # uses examples/*.csv
    python experiments/run_decision_lab.py --receivables my/receivables.csv \
        --obligations my/obligations.csv --financing my/financing.csv --settings my/settings.csv

Console output is ASCII (amounts in INR). ``response.json`` and ``report.md``
are written as UTF-8 under ``--out-dir``.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from decision_lab.evaluation import (  # noqa: E402
    evaluate_on_realization,
    realization_seed,
    sample_realization,
)
from decision_lab.ingest import IngestionError, load_case_from_files  # noqa: E402
from decision_lab.models import ActionDecision  # noqa: E402
from decision_lab.policies import POLICIES  # noqa: E402
from decision_lab.report import build_evidence_response, validate_policy_names  # noqa: E402

EXAMPLES = ROOT / "examples"


def inr(value: float) -> str:
    return f"INR {value:,.0f}"


def monte_carlo_summary(invoices, obligations, scenario, actions_by_policy, realizations: int) -> dict:
    sums = {name: {"shortfall_days": 0.0, "with_shortfall": 0, "cost": 0.0} for name in actions_by_policy}
    for r in range(realizations):
        realized, days = sample_realization(invoices, scenario, realization_seed(scenario.seed, 0, r))
        outcomes = evaluate_on_realization(invoices, obligations, realized, days, actions_by_policy)
        for name, outcome in outcomes.items():
            sums[name]["shortfall_days"] += outcome.shortfall_days
            sums[name]["with_shortfall"] += 1 if outcome.shortfall_days > 0 else 0
            sums[name]["cost"] += outcome.total_action_cost
    n = max(realizations, 1)
    return {
        name: {
            "realizations": realizations,
            "mean_shortfall_days": values["shortfall_days"] / n,
            "share_with_shortfall": values["with_shortfall"] / n,
            "mean_total_action_cost": values["cost"] / n,
        }
        for name, values in sums.items()
    }


def render_report(response: dict, warnings: list[str], mc: dict, inputs: dict) -> str:
    lines = [
        "# Decision Lab Report",
        "",
        f"> {response['disclaimer']}",
        "",
        "## Inputs",
        "",
        *[f"- {name}: `{path}`" for name, path in inputs.items()],
        "",
    ]
    if warnings:
        lines += ["## Ingestion warnings", "", *[f"- {w}" for w in warnings], ""]
    lines += [
        "## Policy comparison (one simulated payment realization)",
        "",
        "| Policy | Shortfall days | Minimum cash (INR) | Financing cost (INR) | Follow-up cost (INR) | Financed (INR) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in response["results"]:
        m = row["metrics"]
        lines.append(
            f"| {row['policy']} | {m['cash_shortfall_days']} | {m['minimum_cash']:,.0f} | {m['financing_cost']:,.0f} "
            f"| {m['follow_up_cost']:,.0f} | {m['financed_amount']:,.0f} |"
        )
    lines += [
        "",
        f"## Monte Carlo summary ({next(iter(mc.values()))['realizations'] if mc else 0} realizations)",
        "",
        "| Policy | Mean shortfall days | Share with shortfall | Mean action cost (INR) |",
        "|---|---:|---:|---:|",
    ]
    for name, values in mc.items():
        lines.append(
            f"| {name} | {values['mean_shortfall_days']:.2f} | {values['share_with_shortfall']:.0%} "
            f"| {values['mean_total_action_cost']:,.0f} |"
        )
    lines += [
        "",
        f"## Evidence table (planning view: `{response['planning_view']}`, base policy `{response['base_policy']}`)",
        "",
        "| Action | Applied | Skipped (reasons) | Financing cost | Follow-up cost | Minimum cash | Shortfall days | Receivables accelerated |",
        "|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for row in response["action_evidence_table"]:
        reasons = ", ".join(f"{k}: {v}" for k, v in row["skipped_reasons"].items()) or "-"
        lines.append(
            f"| {row['label']} | {row['applied_invoice_count']} | {row['skipped_invoice_count']} ({reasons}) "
            f"| {row['financing_cost']:,.0f} | {row['follow_up_cost']:,.0f} | {row['minimum_cash']:,.0f} "
            f"| {row['cash_shortfall_days']} | {row['receivables_accelerated']:,.0f} |"
        )
    lines += ["", "## Explanations", ""]
    comparison = response["explanations"]["comparison"]
    if comparison:
        lines += [comparison["text"], ""]
    for explanation in response["explanations"]["invoices"]:
        lines.append(f"- **{explanation['subject']}**: {explanation['text']}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare receivables actions on CSV inputs.")
    parser.add_argument("--receivables", type=Path, default=EXAMPLES / "receivables.csv")
    parser.add_argument("--obligations", type=Path, default=EXAMPLES / "obligations.csv")
    parser.add_argument("--financing", type=Path, default=EXAMPLES / "financing.csv")
    parser.add_argument("--settings", type=Path, default=EXAMPLES / "settings.csv")
    parser.add_argument("--policies", nargs="*", default=None)
    parser.add_argument("--base-policy", default="optimizer")
    parser.add_argument("--realizations", type=int, default=50)
    parser.add_argument("--max-counterfactual-invoices", type=int, default=10)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "decision-lab")
    args = parser.parse_args(argv)

    try:
        validate_policy_names(args.policies, args.base_policy)
    except ValueError as exc:
        print(f"ERROR: {exc}. Known policies: {', '.join(POLICIES)}")
        return 2
    try:
        invoices, obligations, scenario, warnings = load_case_from_files(
            args.receivables, args.obligations, args.financing, args.settings
        )
    except IngestionError as exc:
        print("ERROR: input files could not be loaded:")
        for error in exc.errors:
            print(f"  - {error}")
        return 2

    response = build_evidence_response(
        invoices, obligations, scenario, args.policies, args.base_policy, args.max_counterfactual_invoices
    )
    response["ingestion_warnings"] = warnings
    actions_by_policy = {
        row["policy"]: [ActionDecision(**a) for a in row["actions"]]
        for row in response["results"]
    }
    mc = monte_carlo_summary(invoices, obligations, scenario, actions_by_policy, max(args.realizations, 0))
    response["monte_carlo"] = mc

    print("MSME Receivables Decision Lab (research prototype)")
    print(f"Open invoices: {len(invoices)}; obligations: {len(obligations)}; as of {scenario.as_of_date.isoformat()}")
    for warning in warnings:
        print(f"WARNING: {warning}")
    print()
    print(f"{'Policy':30s} {'SF days':>7s} {'Min cash':>18s} {'Action cost':>16s} {'MC mean SF':>10s}")
    for row in response["results"]:
        m = row["metrics"]
        mc_row = mc.get(row["policy"], {})
        print(
            f"{row['policy']:30s} {m['cash_shortfall_days']:7d} {inr(m['minimum_cash']):>18s} "
            f"{inr(m['financing_cost'] + m['follow_up_cost']):>16s} {mc_row.get('mean_shortfall_days', 0.0):10.2f}"
        )
    print()
    print(f"Evidence table (planning view: {response['planning_view']})")
    print(f"{'Action':10s} {'Applied':>7s} {'Skipped':>7s} {'Cost':>16s} {'Min cash':>18s} {'SF days':>7s} {'Accelerated':>18s}")
    for row in response["action_evidence_table"]:
        print(
            f"{row['label']:10s} {row['applied_invoice_count']:7d} {row['skipped_invoice_count']:7d} "
            f"{inr(row['financing_cost'] + row['follow_up_cost']):>16s} {inr(row['minimum_cash']):>18s} "
            f"{row['cash_shortfall_days']:7d} {inr(row['receivables_accelerated']):>18s}"
        )

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out_dir / timestamp
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "response.json").write_text(json.dumps(response, indent=2, ensure_ascii=False), encoding="utf-8")
    inputs = {
        "receivables": args.receivables.as_posix(),
        "obligations": args.obligations.as_posix(),
        "financing": args.financing.as_posix(),
        "settings": args.settings.as_posix(),
    }
    (out_dir / "report.md").write_text(render_report(response, warnings, mc, inputs), encoding="utf-8")
    print()
    print(f"Wrote {out_dir / 'response.json'}")
    print(f"Wrote {out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
