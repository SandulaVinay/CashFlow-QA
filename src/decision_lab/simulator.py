"""Deterministic counterfactual cash simulator (financing-terms-v2).

Every cash consequence of an action comes from :func:`action_effect` /
:func:`action_cash_flows`. The simulator *and* every planner use them, so the
plan a policy scores is the plan the simulator replays.

Semantics (see ``docs/financing-model-assumptions.md``):

* WAIT: the buyer pays the full amount on the base payment day ``r``.
* FOLLOW_UP: a cost ``c`` on day 0. If it succeeds, payment moves to
  ``max(D, r - accel)`` (never before the due day ``D``, never later than
  ``r``); otherwise it stays on ``r``.
* FINANCE_TREDS (without recourse): advance and discount on day 0; the
  discount runs over the due-day tenor ``max(1, D)``; any residual
  ``A - adv`` is released on ``D``. Cost and timing do not depend on ``r``.
* FINANCE_OTHER (OD/OTHER, with recourse): advance and fees on day 0; on the
  realized day ``r`` the buyer pays ``A``, the advance is repaid and interest
  over ``max(1, r)`` days is paid. If ``r`` falls after the horizon, those
  flows are outside the ledger, interest accrued to the horizon is counted in
  the metrics and the advance is reported as outstanding.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from .behaviour import (
    due_day,
    expected_payment_day,
    follow_up_succeeds,
    realized_payment_day,
)
from .models import (
    ActionDecision,
    DailyCashPoint,
    FinancingOffer,
    Invoice,
    Obligation,
    Scenario,
    SimulationMetrics,
    SimulationResult,
)

CashFlowKind = Literal[
    "collection",
    "residual_release",
    "financing_inflow",
    "financing_cost",
    "financing_repayment",
    "follow_up_cost",
]

# Sign of each flow kind in the cash ledger. CashFlow.amount is never negative.
FLOW_SIGN: dict[str, int] = {
    "collection": 1,
    "residual_release": 1,
    "financing_inflow": 1,
    "financing_cost": -1,
    "financing_repayment": -1,
    "follow_up_cost": -1,
}
_KIND_INDEX = {
    "collection": 0,
    "residual_release": 1,
    "financing_inflow": 2,
    "financing_cost": 3,
    "financing_repayment": 4,
    "follow_up_cost": 5,
}


def offer_for_source(scenario: Scenario, source: str) -> FinancingOffer:
    for offer in scenario.financing_offers:
        if offer.source == source:
            return offer
    raise ValueError(f"No financing offer configured for source={source}")


def _find_offer(scenario: Scenario, source: str) -> FinancingOffer | None:
    for offer in scenario.financing_offers:
        if offer.source == source:
            return offer
    return None


@dataclass(frozen=True)
class FinancingTerms:
    advance_amount: float
    interest_cost: float
    fee_cost: float
    residual_receivable: float
    tenor_days: int = 0
    recourse: bool = False

    @property
    def total_cost(self) -> float:
        return self.interest_cost + self.fee_cost


def financing_terms(
    invoice: Invoice,
    scenario: Scenario,
    source: str,
    payment_day: int | None = None,
) -> FinancingTerms:
    """Advance, interest and fees for financing one invoice from ``source``.

    TReDS: without recourse, tenor ``max(1, due_day)`` (``payment_day`` is
    ignored). OD/OTHER: with recourse, tenor ``max(1, payment_day)`` where
    ``payment_day`` defaults to the expected payment day. The interest here is
    the full-tenor interest; the simulator caps OD interest at the horizon for
    repayments that fall after it.
    """
    offer = offer_for_source(scenario, source)
    advance = min(invoice.amount * offer.advance_rate, offer.max_amount)
    if source == "TReDS":
        tenor = max(1, due_day(invoice, scenario))
        recourse = False
        residual = invoice.amount - advance
    else:
        base = payment_day if payment_day is not None else expected_payment_day(invoice, scenario)
        tenor = max(1, base)
        recourse = True
        residual = 0.0
    interest = advance * offer.annual_rate * tenor / 365.0
    fees = invoice.amount * offer.fee_rate
    return FinancingTerms(
        advance_amount=advance,
        interest_cost=interest,
        fee_cost=fees,
        residual_receivable=residual,
        tenor_days=tenor,
        recourse=recourse,
    )


@dataclass(frozen=True)
class CashFlow:
    day: int
    kind: CashFlowKind
    amount: float


def treds_infeasible_reason(invoice: Invoice, scenario: Scenario) -> str | None:
    if not invoice.eligible_for_treds:
        return "not TReDS-eligible"
    if due_day(invoice, scenario) < 1:
        return "due date not in the future"
    if _find_offer(scenario, "TReDS") is None:
        return "no TReDS offer"
    return None


def treds_feasible(invoice: Invoice, scenario: Scenario) -> bool:
    """Eligible, due at least one day after ``as_of_date`` and a TReDS offer exists."""
    return treds_infeasible_reason(invoice, scenario) is None


class ActionEffect:
    """Cash flows plus metric contributions of one action on one invoice."""

    __slots__ = (
        "flows",
        "financing_interest",
        "financing_fees",
        "follow_up_cost",
        "financed",
        "residual",
        "accelerated",
        "financed_count",
        "follow_up_count",
        "outstanding",
    )

    def __init__(self) -> None:
        self.flows: list[tuple[int, str, float]] = []
        self.financing_interest = 0.0
        self.financing_fees = 0.0
        self.follow_up_cost = 0.0
        self.financed = 0.0
        self.residual = 0.0
        self.accelerated = 0.0
        self.financed_count = 0
        self.follow_up_count = 0
        self.outstanding = 0.0

    @property
    def financing_cost(self) -> float:
        return self.financing_interest + self.financing_fees

    @property
    def total_cost(self) -> float:
        return self.financing_interest + self.financing_fees + self.follow_up_cost


def action_effect(
    invoice: Invoice,
    action: str,
    source: str | None,
    scenario: Scenario,
    payment_day: int,
    follow_up_success: bool,
) -> ActionEffect:
    """Single source of truth for one action's cash flows and metric terms."""
    effect = ActionEffect()
    amount = invoice.amount
    r = payment_day
    horizon = scenario.horizon_days
    flows = effect.flows

    if action == "WAIT":
        flows.append((r, "collection", amount))
        return effect

    if action == "FOLLOW_UP":
        c = scenario.follow_up_cost_per_invoice
        if c > 0:
            flows.append((0, "follow_up_cost", c))
        effect.follow_up_cost = c
        day = r
        if follow_up_success:
            day = min(r, max(due_day(invoice, scenario), r - scenario.follow_up_acceleration_days))
        if day < r:
            effect.accelerated = amount
            effect.follow_up_count = 1
        flows.append((day, "collection", amount))
        return effect

    if action == "FINANCE_TREDS":
        offer = offer_for_source(scenario, "TReDS")
        d = due_day(invoice, scenario)
        adv = min(amount * offer.advance_rate, offer.max_amount)
        disc = adv * offer.annual_rate * max(1, d) / 365.0
        fee = amount * offer.fee_rate
        flows.append((0, "financing_inflow", adv))
        if disc + fee > 0:
            flows.append((0, "financing_cost", disc + fee))
        residual = amount - adv
        if residual > 0:
            flows.append((d, "residual_release", residual))
        effect.financing_interest = disc
        effect.financing_fees = fee
        effect.financed = adv
        effect.residual = residual
        effect.accelerated = adv
        effect.financed_count = 1
        return effect

    if action == "FINANCE_OTHER":
        src = source or "OD"
        offer = offer_for_source(scenario, src)
        adv = min(amount * offer.advance_rate, offer.max_amount)
        fee = amount * offer.fee_rate
        interest_full = adv * offer.annual_rate * max(1, r) / 365.0
        flows.append((0, "financing_inflow", adv))
        if fee > 0:
            flows.append((0, "financing_cost", fee))
        flows.append((r, "collection", amount))
        flows.append((r, "financing_repayment", adv))
        if interest_full > 0:
            flows.append((r, "financing_cost", interest_full))
        if r > horizon:
            effect.financing_interest = adv * offer.annual_rate * horizon / 365.0
            effect.outstanding = adv
        else:
            effect.financing_interest = interest_full
        effect.financing_fees = fee
        effect.financed = adv
        effect.accelerated = adv
        effect.financed_count = 1
        return effect

    raise ValueError(f"Unknown action: {action}")


def action_cash_flows(
    invoice: Invoice,
    action: ActionDecision,
    scenario: Scenario,
    payment_day: int,
    follow_up_success: bool,
) -> list[CashFlow]:
    """Public view of :func:`action_effect` as typed :class:`CashFlow` items.

    Flows may fall after the horizon; the ledger drops those (never pulls them
    forward).
    """
    effect = action_effect(
        invoice,
        action.action,
        action.financing_source,
        scenario,
        payment_day,
        follow_up_success,
    )
    return [CashFlow(day, kind, amount) for day, kind, amount in effect.flows]  # type: ignore[arg-type]


def obligation_day(obligation: Obligation, scenario: Scenario) -> int | None:
    """Ledger day of an obligation: overdue payables (dated before ``as_of_date``)
    are due immediately (day 0); obligations after the horizon are ignored (None)."""
    day = (obligation.date - scenario.as_of_date).days
    if day > scenario.horizon_days:
        return None
    return max(0, day)


def obligation_array(obligations: list[Obligation], scenario: Scenario) -> list[float]:
    arr = [0.0] * (scenario.horizon_days + 1)
    for obligation in obligations:
        day = obligation_day(obligation, scenario)
        if day is not None:
            arr[day] += obligation.amount
    return arr


def validate_unique_invoice_ids(invoices: list[Invoice]) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for invoice in invoices:
        if invoice.invoice_id in seen and invoice.invoice_id not in duplicates:
            duplicates.append(invoice.invoice_id)
        seen.add(invoice.invoice_id)
    if duplicates:
        raise ValueError(f"Duplicate invoice_id: {', '.join(duplicates)}")


def roll_forward(
    opening_cash: float,
    obligations: list[float],
    kind_arrays: list[list[float]],
) -> list[float]:
    """Closing balances from per-day arrays (the one ledger formula)."""
    coll, resid, inflow, cost, repay, fu = kind_arrays
    closing: list[float] = []
    cash = opening_cash
    for d in range(len(obligations)):
        cash = (
            cash
            + coll[d]
            + resid[d]
            + inflow[d]
            - obligations[d]
            - cost[d]
            - repay[d]
            - fu[d]
        )
        closing.append(cash)
    return closing


def add_flows(kind_arrays: list[list[float]], flows, horizon: int, sign: float = 1.0) -> None:
    for day, kind, amount in flows:
        if 0 <= day <= horizon:
            kind_arrays[_KIND_INDEX[kind]][day] += sign * amount


def build_realized_payment_days(
    invoices: list[Invoice],
    scenario: Scenario,
) -> dict[str, int]:
    """Create one common payment-timing realization for all policies."""
    realized: dict[str, int] = {}
    for invoice in invoices:
        stable_offset = int.from_bytes(
            hashlib.sha256(invoice.invoice_id.encode("utf-8")).digest()[:8],
            byteorder="big",
        )
        invoice_rng = random.Random(scenario.seed + stable_offset)
        realized[invoice.invoice_id] = realized_payment_day(
            invoice, scenario, invoice_rng, follow_up=False
        )
    return realized


def _validate_actions(
    invoice_by_id: dict[str, Invoice],
    scenario: Scenario,
    actions: list[ActionDecision],
) -> dict[str, ActionDecision]:
    action_map: dict[str, ActionDecision] = {}
    drawn: dict[str, float] = {}
    for action in actions:
        if action.invoice_id not in invoice_by_id:
            raise ValueError(f"Action references unknown invoice: {action.invoice_id}")
        if action.invoice_id in action_map:
            raise ValueError(f"Duplicate action for invoice: {action.invoice_id}")
        invoice = invoice_by_id[action.invoice_id]
        if action.action == "FINANCE_TREDS":
            if not invoice.eligible_for_treds:
                raise ValueError(
                    f"Invoice is not eligible for TReDS: {action.invoice_id}"
                )
            if due_day(invoice, scenario) < 1:
                raise ValueError(
                    "Invoice is not TReDS-feasible (due date must be at least 1 day "
                    f"after as_of_date): {action.invoice_id}"
                )
            if action.financing_source not in (None, "TReDS"):
                raise ValueError("FINANCE_TREDS action must use the TReDS source")
            offer = offer_for_source(scenario, "TReDS")
            drawn["TReDS"] = drawn.get("TReDS", 0.0) + min(
                invoice.amount * offer.advance_rate, offer.max_amount
            )
        elif action.action == "FINANCE_OTHER":
            if action.financing_source not in (None, "OD", "OTHER"):
                raise ValueError("FINANCE_OTHER action must use OD or OTHER financing")
            source = action.financing_source or "OD"
            offer = offer_for_source(scenario, source)
            drawn[source] = drawn.get(source, 0.0) + min(
                invoice.amount * offer.advance_rate, offer.max_amount
            )
        action_map[action.invoice_id] = action

    for source, total in drawn.items():
        offer = offer_for_source(scenario, source)
        if offer.facility_limit is not None and total > offer.facility_limit + 1e-6:
            raise ValueError(f"Facility limit exceeded for source={source}")
    return action_map


def simulate(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    actions: list[ActionDecision],
    policy_name: str,
    payment_days: dict[str, int] | None = None,
    *,
    include_cash_curve: bool = True,
    follow_up_success: dict[str, bool] | bool | None = None,
) -> SimulationResult:
    """Run one deterministic counterfactual using fixed payment realizations.

    ``payment_days`` are the base (WAIT) payment days. ``follow_up_success``
    overrides the stable-hash success draw: a bool applies to every invoice, a
    dict applies per invoice (missing ids fall back to the draw). With
    ``include_cash_curve=False`` the metrics are identical but ``cash_curve``
    is empty.
    """
    validate_unique_invoice_ids(invoices)
    payment_days = payment_days or build_realized_payment_days(invoices, scenario)
    invoice_by_id = {invoice.invoice_id: invoice for invoice in invoices}
    action_map = _validate_actions(invoice_by_id, scenario, actions)

    horizon = scenario.horizon_days
    kind_arrays = [[0.0] * (horizon + 1) for _ in range(6)]
    obligation_map = obligation_array(obligations, scenario)

    total_interest = 0.0
    total_fees = 0.0
    total_follow_up_cost = 0.0
    total_financed = 0.0
    total_residual = 0.0
    accelerated = 0.0
    financed_count = 0
    follow_up_count = 0
    outstanding = 0.0

    for invoice in invoices:
        action = action_map.get(invoice.invoice_id)
        kind = action.action if action is not None else "WAIT"
        source = action.financing_source if action is not None else None
        success = True
        if kind == "FOLLOW_UP":
            if follow_up_success is None:
                success = follow_up_succeeds(invoice, scenario)
            elif isinstance(follow_up_success, bool):
                success = follow_up_success
            else:
                override = follow_up_success.get(invoice.invoice_id)
                success = (
                    override
                    if override is not None
                    else follow_up_succeeds(invoice, scenario)
                )
        effect = action_effect(
            invoice, kind, source, scenario, payment_days[invoice.invoice_id], success
        )
        add_flows(kind_arrays, effect.flows, horizon)
        total_interest += effect.financing_interest
        total_fees += effect.financing_fees
        total_follow_up_cost += effect.follow_up_cost
        total_financed += effect.financed
        total_residual += effect.residual
        accelerated += effect.accelerated
        financed_count += effect.financed_count
        follow_up_count += effect.follow_up_count
        outstanding += effect.outstanding

    balances = roll_forward(scenario.opening_cash, obligation_map, kind_arrays)
    buffer = scenario.minimum_cash_buffer
    shortfall_days = 0
    shortfall_amount_days = 0.0
    for value in balances:
        if value < buffer:
            shortfall_days += 1
            shortfall_amount_days += buffer - value

    metrics = SimulationMetrics(
        minimum_cash=min(balances),
        maximum_cash=max(balances),
        ending_cash=balances[-1],
        cash_shortfall_days=shortfall_days,
        cash_shortfall_amount_days=shortfall_amount_days,
        financing_cost=total_interest + total_fees,
        financing_interest=total_interest,
        financing_fees=total_fees,
        financed_amount=total_financed,
        residual_receivable=total_residual,
        accelerated_receivables=accelerated,
        financed_invoice_count=financed_count,
        follow_up_invoice_count=follow_up_count,
        follow_up_cost=total_follow_up_cost,
        outstanding_financing_at_horizon=outstanding,
        ending_cash_net_of_outstanding_financing=balances[-1] - outstanding,
    )

    points: list[DailyCashPoint] = []
    if include_cash_curve:
        coll, resid, inflow, cost, repay, fu = kind_arrays
        opening = scenario.opening_cash
        for day in range(horizon + 1):
            points.append(
                DailyCashPoint(
                    day=day,
                    date=scenario.as_of_date + timedelta(days=day),
                    opening_cash=opening,
                    collections=coll[day],
                    residual_release=resid[day],
                    financing_inflow=inflow[day],
                    obligations=obligation_map[day],
                    financing_cost=cost[day],
                    financing_repayment=repay[day],
                    follow_up_cost=fu[day],
                    closing_cash=balances[day],
                )
            )
            opening = balances[day]

    return SimulationResult(
        policy=policy_name,
        actions=actions,
        metrics=metrics,
        cash_curve=points,
        scenario_seed=scenario.seed,
    )
