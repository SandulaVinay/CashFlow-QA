"""Paired out-of-sample evaluation of decided actions (WP3).

Policies decide once on the nominal scenario. Each *realization* then draws
payment days (plus optional unmodeled buyer-level and portfolio-wide shocks)
and a follow-up success draw, and every policy's fixed actions are replayed on
that same realization, together with WAIT as the reference.
"""

from __future__ import annotations

import random
from typing import Callable

from pydantic import BaseModel

from .models import ActionDecision, Invoice, Obligation, Scenario
from .simulator import build_realized_payment_days, simulate


def realization_seed(base: int, portfolio_index: int, r: int) -> int:
    """Deterministic realization seed (never Python ``hash()``)."""
    return base * 1_000_003 + portfolio_index * 10_007 + r


def sample_realization(
    invoices: list[Invoice],
    scenario: Scenario,
    realization_seed: int,
    buyer_shock_probability: float = 0.0,
    buyer_shock_days: tuple[int, int] = (7, 30),
    extra_shock_days: int = 0,
) -> tuple[Scenario, dict[str, int]]:
    """One payment realization with optional shocks the policies do not model.

    Returns the realized scenario (its ``seed`` drives the follow-up success
    draw inside ``simulate``) and base payment days per invoice.
    """
    realized = scenario.model_copy(update={"seed": realization_seed})
    days = build_realized_payment_days(invoices, realized)
    rng = random.Random(realization_seed * 7919 + 17)
    shock: dict[str, int] = {}
    for buyer in sorted({invoice.buyer_id for invoice in invoices}):
        if rng.random() < buyer_shock_probability:
            shock[buyer] = rng.randint(*buyer_shock_days)
    if shock or extra_shock_days:
        for invoice in invoices:
            days[invoice.invoice_id] += shock.get(invoice.buyer_id, 0) + extra_shock_days
    return realized, days


class PairedOutcome(BaseModel):
    policy: str
    shortfall_days: int
    shortfall_amount_days: float
    minimum_cash: float
    financing_cost: float
    follow_up_cost: float
    total_action_cost: float
    financed_amount: float
    accelerated: float
    # max(0, financed_amount - max(0, buffer - min_cash_WAIT))
    unnecessary_financing_amount: float
    # financing_cost * unnecessary_amount / financed_amount (0 when nothing financed)
    unnecessary_financing_cost: float
    # min_cash_policy - min_cash_WAIT on the same realization
    liquidity_gained: float


def evaluate_on_realization(
    invoices: list[Invoice],
    obligations: list[Obligation],
    realized_scenario: Scenario,
    payment_days: dict[str, int],
    actions_by_policy: dict[str, list[ActionDecision]],
) -> dict[str, PairedOutcome]:
    """Replay every policy's fixed actions on one realization (metrics only)."""
    wait = simulate(
        invoices,
        obligations,
        realized_scenario,
        [],
        "wait",
        payment_days=payment_days,
        include_cash_curve=False,
    ).metrics
    wait_gap = max(0.0, realized_scenario.minimum_cash_buffer - wait.minimum_cash)

    outcomes: dict[str, PairedOutcome] = {}
    for policy, actions in actions_by_policy.items():
        m = simulate(
            invoices,
            obligations,
            realized_scenario,
            actions,
            policy,
            payment_days=payment_days,
            include_cash_curve=False,
        ).metrics
        unnecessary = max(0.0, m.financed_amount - wait_gap)
        unnecessary_cost = (
            m.financing_cost * unnecessary / m.financed_amount if m.financed_amount > 0 else 0.0
        )
        outcomes[policy] = PairedOutcome(
            policy=policy,
            shortfall_days=m.cash_shortfall_days,
            shortfall_amount_days=m.cash_shortfall_amount_days,
            minimum_cash=m.minimum_cash,
            financing_cost=m.financing_cost,
            follow_up_cost=m.follow_up_cost,
            total_action_cost=m.financing_cost + m.follow_up_cost,
            financed_amount=m.financed_amount,
            accelerated=m.accelerated_receivables,
            unnecessary_financing_amount=unnecessary,
            unnecessary_financing_cost=unnecessary_cost,
            liquidity_gained=m.minimum_cash - wait.minimum_cash,
        )
    return outcomes


def _decision_set(actions: list[ActionDecision]) -> set[tuple[str, str, str | None]]:
    return {
        (a.invoice_id, a.action, a.financing_source)
        for a in actions
        if a.action != "WAIT"
    }


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def decision_stability(
    policy_fn: Callable[[list[Invoice], list[Obligation], Scenario], list[ActionDecision]],
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    base_actions: list[ActionDecision] | None = None,
) -> float:
    """Mean Jaccard similarity of non-WAIT decisions under small input changes.

    Perturbations: (a) known delay shock + 3 days, (b) opening cash x 0.95.
    Jaccard of two empty sets is 1.0.
    """
    base = _decision_set(
        base_actions if base_actions is not None else policy_fn(invoices, obligations, scenario)
    )
    perturbed = [
        scenario.model_copy(
            update={"payment_delay_shock_days": scenario.payment_delay_shock_days + 3}
        ),
        scenario.model_copy(update={"opening_cash": scenario.opening_cash * 0.95}),
    ]
    scores = [
        _jaccard(base, _decision_set(policy_fn(invoices, obligations, variant)))
        for variant in perturbed
    ]
    return sum(scores) / len(scores)
