"""Evidence table and per-invoice counterfactuals (WP5).

All numbers come from metrics-only ``simulate`` runs on one *planning view*
(payment days plus a follow-up success assumption). Callers pass the
recommended plan's planning view so explanations cite the numbers the
decision was made on: ``trace.planned_days`` and
``trace.assume_follow_up_success`` for an optimizer, otherwise the expected
payment days with follow-up success assumed.
"""

from __future__ import annotations

from pydantic import BaseModel

from .behaviour import expected_payment_day
from .models import ActionDecision, ActionType, Invoice, Obligation, Scenario
from .simulator import simulate, treds_infeasible_reason

ACTION_LABELS: dict[str, str] = {
    "WAIT": "Wait",
    "FOLLOW_UP": "Follow-up",
    "FINANCE_TREDS": "TReDS",
    "FINANCE_OTHER": "OD",
}


def action_label(action: str, source: str | None = None) -> str:
    if action == "FINANCE_OTHER" and source and source != "OD":
        return source
    return ACTION_LABELS[action]


class ActionEvidenceRow(BaseModel):
    action: ActionType
    label: str
    applied_invoice_count: int
    skipped_invoice_count: int
    skipped_reasons: dict[str, int]
    financing_cost: float
    follow_up_cost: float
    minimum_cash: float
    cash_shortfall_days: int
    cash_shortfall_amount_days: float
    receivables_accelerated: float
    financed_amount: float


def _expected_days(invoices: list[Invoice], scenario: Scenario) -> dict[str, int]:
    return {i.invoice_id: expected_payment_day(i, scenario) for i in invoices}


def _offer(scenario: Scenario, source: str):
    return next((o for o in scenario.financing_offers if o.source == source), None)


def action_evidence_table(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    payment_days: dict[str, int] | None = None,
    follow_up_success: bool = True,
) -> list[ActionEvidenceRow]:
    """One row per action applied uniformly to every feasible invoice.

    Rows are WAIT, FOLLOW_UP, FINANCE_TREDS and FINANCE_OTHER (OD). Infeasible
    invoices stay on WAIT and are counted with a reason. The OD row fills
    invoices by due date ascending while the OD facility allows.
    """
    days = payment_days or _expected_days(invoices, scenario)
    rows: list[ActionEvidenceRow] = []

    def build(kind: str, actions: list[ActionDecision], skipped: dict[str, int]) -> ActionEvidenceRow:
        m = simulate(
            invoices,
            obligations,
            scenario,
            actions,
            f"uniform-{kind}",
            payment_days=days,
            include_cash_curve=False,
            follow_up_success=follow_up_success,
        ).metrics
        applied = sum(1 for a in actions if a.action == kind) if kind != "WAIT" else len(invoices)
        return ActionEvidenceRow(
            action=kind,  # type: ignore[arg-type]
            label=ACTION_LABELS[kind],
            applied_invoice_count=applied,
            skipped_invoice_count=sum(skipped.values()),
            skipped_reasons=skipped,
            financing_cost=m.financing_cost,
            follow_up_cost=m.follow_up_cost,
            minimum_cash=m.minimum_cash,
            cash_shortfall_days=m.cash_shortfall_days,
            cash_shortfall_amount_days=m.cash_shortfall_amount_days,
            receivables_accelerated=m.accelerated_receivables,
            financed_amount=m.financed_amount,
        )

    rows.append(build("WAIT", [], {}))
    rows.append(
        build(
            "FOLLOW_UP",
            [ActionDecision(invoice_id=i.invoice_id, action="FOLLOW_UP") for i in invoices],
            {},
        )
    )

    treds_actions: list[ActionDecision] = []
    treds_skipped: dict[str, int] = {}
    for invoice in invoices:
        reason = treds_infeasible_reason(invoice, scenario)
        if reason is None:
            treds_actions.append(
                ActionDecision(invoice_id=invoice.invoice_id, action="FINANCE_TREDS", financing_source="TReDS")
            )
        else:
            treds_skipped[reason] = treds_skipped.get(reason, 0) + 1
    rows.append(build("FINANCE_TREDS", treds_actions, treds_skipped))

    od_actions: list[ActionDecision] = []
    od_skipped: dict[str, int] = {}
    offer = _offer(scenario, "OD")
    if offer is None:
        od_skipped["no OD offer"] = len(invoices)
    else:
        remaining = offer.facility_limit
        for invoice in sorted(invoices, key=lambda i: (i.due_date, i.invoice_id)):
            advance = min(invoice.amount * offer.advance_rate, offer.max_amount)
            if remaining is not None and advance > remaining + 1e-6:
                od_skipped["OD facility exhausted"] = od_skipped.get("OD facility exhausted", 0) + 1
                continue
            if remaining is not None:
                remaining -= advance
            od_actions.append(
                ActionDecision(invoice_id=invoice.invoice_id, action="FINANCE_OTHER", financing_source="OD")
            )
    rows.append(build("FINANCE_OTHER", od_actions, od_skipped))
    return rows


class InvoiceActionOutcome(BaseModel):
    action: ActionType
    financing_source: str | None
    feasible: bool
    infeasible_reason: str | None
    # Metric and delta fields are None when the action is infeasible for this invoice.
    financing_cost: float | None
    follow_up_cost: float | None
    minimum_cash: float | None
    cash_shortfall_days: int | None
    delta_minimum_cash: float | None
    delta_shortfall_days: int | None
    delta_total_cost: float | None


class InvoiceCounterfactualSet(BaseModel):
    invoice_id: str
    recommended_action: ActionType
    recommended_source: str | None
    outcomes: list[InvoiceActionOutcome]

    def outcome_for(self, action: str, source: str | None = None) -> InvoiceActionOutcome:
        for outcome in self.outcomes:
            if outcome.action == action and (
                action != "FINANCE_OTHER" or source is None or outcome.financing_source == source
            ):
                return outcome
        raise KeyError(action)


_COUNTERFACTUAL_ACTIONS: tuple[tuple[str, str | None], ...] = (
    ("WAIT", None),
    ("FOLLOW_UP", None),
    ("FINANCE_TREDS", "TReDS"),
    ("FINANCE_OTHER", "OD"),
)


def invoice_counterfactuals(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    base_actions: list[ActionDecision],
    payment_days: dict[str, int] | None = None,
    follow_up_success: bool = True,
    invoice_ids: list[str] | None = None,
    max_invoices: int = 10,
) -> list[InvoiceCounterfactualSet]:
    """Swap one invoice's action at a time, keeping the rest of the plan fixed.

    Default ids: invoices with a non-WAIT recommended action, then the largest
    by amount, capped at ``max_invoices``. Deltas are versus the base plan.
    """
    days = payment_days or _expected_days(invoices, scenario)
    base_by_id = {a.invoice_id: a for a in base_actions}
    by_id = {i.invoice_id: i for i in invoices}

    def run(actions: list[ActionDecision]):
        return simulate(
            invoices,
            obligations,
            scenario,
            actions,
            "counterfactual",
            payment_days=days,
            include_cash_curve=False,
            follow_up_success=follow_up_success,
        ).metrics

    base = run(base_actions)
    base_cost = base.financing_cost + base.follow_up_cost

    if invoice_ids is None:
        selected = [i.invoice_id for i in invoices if base_by_id.get(i.invoice_id) and base_by_id[i.invoice_id].action != "WAIT"]
        for invoice in sorted(invoices, key=lambda i: (-i.amount, i.invoice_id)):
            if invoice.invoice_id not in selected:
                selected.append(invoice.invoice_id)
        invoice_ids = selected[:max_invoices]
    else:
        unknown = [iid for iid in invoice_ids if iid not in by_id]
        if unknown:
            raise ValueError(f"Unknown invoice ids: {unknown}")

    out: list[InvoiceCounterfactualSet] = []
    for iid in invoice_ids:
        invoice = by_id[iid]
        recommended = base_by_id.get(iid, ActionDecision(invoice_id=iid, action="WAIT"))
        outcomes: list[InvoiceActionOutcome] = []
        options = list(_COUNTERFACTUAL_ACTIONS)
        if recommended.action == "FINANCE_OTHER" and (recommended.financing_source or "OD") != "OD":
            options.append(("FINANCE_OTHER", recommended.financing_source))
        for kind, source in options:
            reason: str | None = None
            if kind == "FINANCE_TREDS":
                reason = treds_infeasible_reason(invoice, scenario)
            elif kind == "FINANCE_OTHER" and _offer(scenario, source or "OD") is None:
                reason = f"no {source or 'OD'} offer"
            metrics = None
            if reason is None:
                candidate = ActionDecision(invoice_id=iid, action=kind, financing_source=source)
                actions = [candidate if a.invoice_id == iid else a for a in base_actions]
                if iid not in base_by_id:
                    actions.append(candidate)
                try:
                    metrics = run(actions)
                except ValueError as exc:
                    if "Facility limit exceeded" not in str(exc):
                        raise
                    reason = f"{source} facility exhausted"
            if metrics is None:
                outcomes.append(
                    InvoiceActionOutcome(
                        action=kind,  # type: ignore[arg-type]
                        financing_source=source,
                        feasible=False,
                        infeasible_reason=reason,
                        financing_cost=None,
                        follow_up_cost=None,
                        minimum_cash=None,
                        cash_shortfall_days=None,
                        delta_minimum_cash=None,
                        delta_shortfall_days=None,
                        delta_total_cost=None,
                    )
                )
                continue
            outcomes.append(
                InvoiceActionOutcome(
                    action=kind,  # type: ignore[arg-type]
                    financing_source=source,
                    feasible=True,
                    infeasible_reason=None,
                    financing_cost=metrics.financing_cost,
                    follow_up_cost=metrics.follow_up_cost,
                    minimum_cash=metrics.minimum_cash,
                    cash_shortfall_days=metrics.cash_shortfall_days,
                    delta_minimum_cash=metrics.minimum_cash - base.minimum_cash,
                    delta_shortfall_days=metrics.cash_shortfall_days - base.cash_shortfall_days,
                    delta_total_cost=metrics.financing_cost + metrics.follow_up_cost - base_cost,
                )
            )
        out.append(
            InvoiceCounterfactualSet(
                invoice_id=iid,
                recommended_action=recommended.action,
                recommended_source=recommended.financing_source,
                outcomes=outcomes,
            )
        )
    return out
