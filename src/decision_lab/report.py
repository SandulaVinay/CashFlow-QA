"""Shared evidence response builder for the CLI and the API (WP7)."""

from __future__ import annotations

from .behaviour import expected_payment_day
from .engine import compare_policies
from .evidence import action_evidence_table, invoice_counterfactuals
from .explain import explain_invoice_action, explain_policy_comparison
from .models import Invoice, Obligation, Scenario
from .policies import OPTIMIZER_POLICIES, POLICIES, optimize_with_trace

DISCLAIMER = (
    "Research prototype. Results come from a deterministic simulator with heuristic payment-timing "
    "assumptions and user-supplied financing terms; they are not financial advice, not a credit "
    "decision and not validated on real outcomes. The implementation gate result is in "
    "docs/implementation-gate-result.md."
)


def _optimizer_config_for(policy: str):
    fn = POLICIES[policy]
    return getattr(fn, "config")


def validate_policy_names(policy_names: list[str] | None, base_policy: str) -> None:
    unknown = [name for name in (policy_names or []) if name not in POLICIES]
    if unknown:
        raise ValueError(f"Unknown policy: {', '.join(unknown)}")
    if base_policy not in POLICIES:
        raise ValueError(f"Unknown base policy: {base_policy}")


def build_evidence_response(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    policy_names: list[str] | None,
    base_policy: str,
    max_counterfactual_invoices: int = 10,
) -> dict:
    """Policy comparison, evidence table, counterfactuals and explanations.

    The evidence table, counterfactuals and invoice explanations use the base
    policy's planning view: the optimizer's quantile days and follow-up
    assumption when the base policy is an optimizer, otherwise expected days
    with follow-up success assumed.
    """
    validate_policy_names(policy_names, base_policy)
    names = list(policy_names or POLICIES.keys())
    results = compare_policies(invoices, obligations, scenario, names)

    trace = None
    if base_policy in OPTIMIZER_POLICIES:
        config = _optimizer_config_for(base_policy)
        base_actions, trace = optimize_with_trace(invoices, obligations, scenario, config)
        planned_days = trace.planned_days
        follow_up_success = trace.assume_follow_up_success
        planning_view = f"optimizer_quantile_q={config.risk_quantile}"
    else:
        base_actions = POLICIES[base_policy](invoices, obligations, scenario)
        planned_days = {i.invoice_id: expected_payment_day(i, scenario) for i in invoices}
        follow_up_success = True
        planning_view = "expected"

    table = action_evidence_table(
        invoices, obligations, scenario, payment_days=planned_days, follow_up_success=follow_up_success
    )
    counterfactuals = invoice_counterfactuals(
        invoices,
        obligations,
        scenario,
        base_actions,
        payment_days=planned_days,
        follow_up_success=follow_up_success,
        max_invoices=max_counterfactual_invoices,
    )
    by_id = {i.invoice_id: i for i in invoices}
    invoice_explanations = [
        explain_invoice_action(cf, by_id[cf.invoice_id], scenario, planned_days[cf.invoice_id])
        for cf in counterfactuals
    ]
    comparison = explain_policy_comparison(results, invoices, scenario) if results else None

    response = {
        "results": [
            {
                "policy": r.policy,
                "metrics": r.metrics.model_dump(mode="json"),
                "actions": [a.model_dump(mode="json") for a in r.actions],
            }
            for r in results
        ],
        "base_policy": base_policy,
        "recommended_actions": [a.model_dump(mode="json") for a in base_actions],
        "planning_view": planning_view,
        "planning_view_follow_up_success": follow_up_success,
        "action_evidence_table": [row.model_dump(mode="json") for row in table],
        "invoice_counterfactuals": [cf.model_dump(mode="json") for cf in counterfactuals],
        "explanations": {
            "invoices": [e.model_dump(mode="json") for e in invoice_explanations],
            "comparison": comparison.model_dump(mode="json") if comparison else None,
        },
        "optimizer_trace": trace.to_dict() if trace is not None else None,
        "disclaimer": DISCLAIMER,
    }
    return response
