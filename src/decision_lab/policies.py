"""Decision policies (decision-lab-v3).

Every policy is a ``PolicyFn``: it sees invoices, obligations and the nominal
scenario and returns one ``ActionDecision`` per invoice, all taken on day 0.

No-hindsight rule: policies never read ``scenario.seed`` and never call
``realized_payment_day``, ``build_realized_payment_days`` or
``follow_up_succeeds``. They plan on ``expected_payment_day`` (baselines) or
``quantile_payment_day`` (optimizer) and score plans with the same
``action_effect`` ledger the simulator replays.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable

from .behaviour import (
    due_day,
    expected_payment_day,
    payment_delay_risk,
    quantile_payment_day,
)
from .models import ActionDecision, Invoice, Obligation, Scenario
from .simulator import (
    FLOW_SIGN,
    action_effect,
    add_flows,
    obligation_array,
    roll_forward,
    treds_feasible,
)

PolicyFn = Callable[[list[Invoice], list[Obligation], Scenario], list[ActionDecision]]

CASH_THRESHOLD_LOOKAHEAD_DAYS = 30


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _wait_actions(invoices: list[Invoice]) -> list[ActionDecision]:
    return [ActionDecision(invoice_id=i.invoice_id, action="WAIT") for i in invoices]


def _expected_days(invoices: list[Invoice], scenario: Scenario) -> dict[str, int]:
    return {i.invoice_id: expected_payment_day(i, scenario) for i in invoices}


def _offer(scenario: Scenario, source: str):
    for offer in scenario.financing_offers:
        if offer.source == source:
            return offer
    return None


def advance_amount(invoice: Invoice, scenario: Scenario, source: str) -> float:
    offer = _offer(scenario, source)
    if offer is None:
        return 0.0
    return min(invoice.amount * offer.advance_rate, offer.max_amount)


def planned_cash_path(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    actions: dict[str, ActionDecision],
    planned_days: dict[str, int],
    assume_follow_up_success: bool,
) -> list[float]:
    """Planned closing balances using the simulator's ledger and flows."""
    horizon = scenario.horizon_days
    arrays = [[0.0] * (horizon + 1) for _ in range(6)]
    for invoice in invoices:
        action = actions.get(invoice.invoice_id)
        kind = action.action if action is not None else "WAIT"
        source = action.financing_source if action is not None else None
        effect = action_effect(
            invoice,
            kind,
            source,
            scenario,
            planned_days[invoice.invoice_id],
            assume_follow_up_success,
        )
        add_flows(arrays, effect.flows, horizon)
    return roll_forward(scenario.opening_cash, obligation_array(obligations, scenario), arrays)


def _gap_of_path(path: list[float], buffer: float, through_day: int | None) -> float:
    last = len(path) - 1 if through_day is None else min(through_day, len(path) - 1)
    minimum = min(path[: last + 1])
    return max(0.0, buffer - minimum)


def _expected_gap(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    through_day: int | None = None,
) -> float:
    """``max(0, buffer - min closing balance)`` of the WAIT plan on expected days.

    The minimum is taken over closing balances of days ``0..through_day``
    (default: the whole horizon), matching the simulator's shortfall metric.
    """
    path = planned_cash_path(
        invoices, obligations, scenario, {}, _expected_days(invoices, scenario), True
    )
    return _gap_of_path(path, scenario.minimum_cash_buffer, through_day)


class FacilityTracker:
    """Remaining portfolio facility per financing source (``None`` = unlimited)."""

    def __init__(self, scenario: Scenario) -> None:
        self.remaining: dict[str, float | None] = {
            offer.source: offer.facility_limit for offer in scenario.financing_offers
        }

    def can_draw(self, source: str, amount: float) -> bool:
        if source not in self.remaining:
            return False
        remaining = self.remaining[source]
        return remaining is None or amount <= remaining + 1e-6

    def draw(self, source: str, amount: float) -> None:
        if not self.can_draw(source, amount):
            raise ValueError(f"Facility limit exceeded for source={source}")
        remaining = self.remaining[source]
        if remaining is not None:
            self.remaining[source] = remaining - amount

    def release(self, source: str, amount: float) -> None:
        remaining = self.remaining.get(source)
        if remaining is not None:
            self.remaining[source] = remaining + amount


def choose_financing(
    invoice: Invoice, scenario: Scenario, tracker: FacilityTracker
) -> ActionDecision | None:
    """TReDS when feasible, else OD, else OTHER (subject to facilities).

    Draws the advance from ``tracker`` when an action is returned.
    """
    candidates: list[tuple[str, str]] = []
    if treds_feasible(invoice, scenario):
        candidates.append(("FINANCE_TREDS", "TReDS"))
    candidates.append(("FINANCE_OTHER", "OD"))
    candidates.append(("FINANCE_OTHER", "OTHER"))
    for kind, source in candidates:
        if _offer(scenario, source) is None:
            continue
        advance = advance_amount(invoice, scenario, source)
        if tracker.can_draw(source, advance):
            tracker.draw(source, advance)
            return ActionDecision(
                invoice_id=invoice.invoice_id, action=kind, financing_source=source
            )
    return None


def _finance_ranked(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    ranked: list[Invoice],
    gap: float,
    base_actions: dict[str, ActionDecision] | None = None,
) -> list[ActionDecision]:
    """Naive baseline sizing (kept deliberately).

    Finance invoices in rank order and count ``covered += advance`` until the
    expected gap is covered. It ignores *when* the advance arrives relative to
    the breach, which is what the optimizer improves on.
    """
    action_by_id = {a.invoice_id: a for a in _wait_actions(invoices)}
    if base_actions:
        action_by_id.update(base_actions)
    if gap <= 0:
        return [action_by_id[i.invoice_id] for i in invoices]

    tracker = FacilityTracker(scenario)
    covered = 0.0
    for invoice in ranked:
        if covered >= gap:
            break
        decision = choose_financing(invoice, scenario, tracker)
        if decision is None:
            continue
        action_by_id[invoice.invoice_id] = decision
        covered += advance_amount(invoice, scenario, decision.financing_source or "OD")
    return [action_by_id[i.invoice_id] for i in invoices]


def _subset_actions(invoices: list[Invoice], selected_ids: set[str]) -> list[ActionDecision]:
    return [
        ActionDecision(
            invoice_id=invoice.invoice_id,
            action="FINANCE_TREDS" if invoice.invoice_id in selected_ids else "WAIT",
            financing_source="TReDS" if invoice.invoice_id in selected_ids else None,
        )
        for invoice in invoices
    ]


def _expected_candidate_score(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    selected_ids: set[str],
    expected_payment_days: dict[str, int],
) -> tuple[int, float, int]:
    """(shortfall days, financing cost, financed count) of a TReDS subset.

    Uses the simulator's ``action_effect`` ledger on the given payment days, so
    it matches ``simulate`` exactly for the same actions and days.
    """
    actions = {a.invoice_id: a for a in _subset_actions(invoices, selected_ids)}
    path = planned_cash_path(
        invoices, obligations, scenario, actions, expected_payment_days, True
    )
    total_cost = 0.0
    for invoice in invoices:
        if invoice.invoice_id in selected_ids:
            total_cost += action_effect(
                invoice,
                "FINANCE_TREDS",
                "TReDS",
                scenario,
                expected_payment_days[invoice.invoice_id],
                True,
            ).financing_cost
    buffer = scenario.minimum_cash_buffer
    shortfall_days = sum(1 for value in path if value < buffer)
    return shortfall_days, total_cost, len(selected_ids)


# ---------------------------------------------------------------------------
# Reference and baseline policies
# ---------------------------------------------------------------------------


def wait_policy(invoices, obligations, scenario):
    """Reference: do nothing."""
    return _wait_actions(invoices)


def follow_up_all(invoices, obligations, scenario):
    """Reference: follow up every invoice expected to be paid after its due day."""
    return [
        ActionDecision(
            invoice_id=i.invoice_id,
            action=(
                "FOLLOW_UP"
                if expected_payment_day(i, scenario) > due_day(i, scenario)
                else "WAIT"
            ),
        )
        for i in invoices
    ]


def largest_first(invoices, obligations, scenario):
    """Finance the largest invoices until the expected gap is covered."""
    return _finance_ranked(
        invoices,
        obligations,
        scenario,
        sorted(invoices, key=lambda x: x.amount, reverse=True),
        _expected_gap(invoices, obligations, scenario),
    )


def earliest_due_first(invoices, obligations, scenario):
    """Oldest overdue first: finance by due date ascending until the gap is covered."""
    return _finance_ranked(
        invoices,
        obligations,
        scenario,
        sorted(invoices, key=lambda x: x.due_date),
        _expected_gap(invoices, obligations, scenario),
    )


def highest_delay_risk_first(invoices, obligations, scenario):
    """Finance the riskiest payers (heuristic delay risk) first."""
    return _finance_ranked(
        invoices,
        obligations,
        scenario,
        sorted(invoices, key=payment_delay_risk, reverse=True),
        _expected_gap(invoices, obligations, scenario),
    )


def cash_threshold(invoices, obligations, scenario):
    """Reactive treasurer: acts only on an expected breach in the next 30 days.

    The gap is measured on days ``0..CASH_THRESHOLD_LOOKAHEAD_DAYS`` only;
    later dips are ignored. Financing is then sized largest-first.

    Semantics changed in v0.2.0: previously this was identical to
    ``largest_first`` whenever any breach existed in the horizon.
    """
    gap = _expected_gap(
        invoices, obligations, scenario, through_day=CASH_THRESHOLD_LOOKAHEAD_DAYS
    )
    return _finance_ranked(
        invoices,
        obligations,
        scenario,
        sorted(invoices, key=lambda x: x.amount, reverse=True),
        gap,
    )


def follow_up_plus_largest_first(invoices, obligations, scenario):
    """Follow up every late invoice, then finance largest-first.

    The gap is recomputed with follow-ups applied when the follow-up success
    probability is at least 0.5 (otherwise the WAIT gap is used). A financed
    invoice replaces its follow-up.
    """
    base = {a.invoice_id: a for a in follow_up_all(invoices, obligations, scenario)}
    if scenario.follow_up_success_probability >= 0.5:
        path = planned_cash_path(
            invoices, obligations, scenario, base, _expected_days(invoices, scenario), True
        )
        gap = _gap_of_path(path, scenario.minimum_cash_buffer, None)
    else:
        gap = _expected_gap(invoices, obligations, scenario)
    return _finance_ranked(
        invoices,
        obligations,
        scenario,
        sorted(invoices, key=lambda x: x.amount, reverse=True),
        gap,
        base_actions=base,
    )


# ---------------------------------------------------------------------------
# Optimizer v2
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OptimizerConfig:
    risk_quantile: float = 0.75
    # lambda_day = rate / 365: cost per rupee-day below the buffer. The defaults
    # (q = 0.75, rate = 1.0) are the values the implementation gate calibrated
    # on held-out seeds (docs/implementation-gate-result.md). The gate itself
    # re-calibrates over its own grid and never relies on these defaults.
    shortfall_penalty_annual_rate: float = 1.0
    use_follow_up: bool = True
    safety_margin_fraction: float = 0.0


# Registered default: the gate-calibrated configuration (same as OptimizerConfig()).
CALIBRATED_OPTIMIZER_CONFIG = OptimizerConfig(risk_quantile=0.75, shortfall_penalty_annual_rate=1.0)


@dataclass(frozen=True)
class OptimizerTrace:
    planned_days: dict[str, int]
    planned_closing_cash: list[float]
    planned_shortfall_days: int
    planned_shortfall_amount_days: float
    financing_cost: float
    follow_up_cost: float
    objective_value: float
    unresolved_breach_days: list[int]
    iterations: int
    assume_follow_up_success: bool
    config: OptimizerConfig = field(default_factory=OptimizerConfig)

    def to_dict(self) -> dict:
        return {
            "planned_days": dict(self.planned_days),
            "planned_closing_cash": list(self.planned_closing_cash),
            "planned_shortfall_days": self.planned_shortfall_days,
            "planned_shortfall_amount_days": self.planned_shortfall_amount_days,
            "financing_cost": self.financing_cost,
            "follow_up_cost": self.follow_up_cost,
            "objective_value": self.objective_value,
            "unresolved_breach_days": list(self.unresolved_breach_days),
            "iterations": self.iterations,
            "assume_follow_up_success": self.assume_follow_up_success,
            "config": {
                "risk_quantile": self.config.risk_quantile,
                "shortfall_penalty_annual_rate": self.config.shortfall_penalty_annual_rate,
                "use_follow_up": self.config.use_follow_up,
                "safety_margin_fraction": self.config.safety_margin_fraction,
            },
        }


def _signed(flows) -> list[tuple[int, float]]:
    return [(day, FLOW_SIGN[kind] * amount) for day, kind, amount in flows]


def _path_change(diff: list[tuple[int, float]], horizon: int) -> list[float]:
    """Change in closing balances (cumulative) caused by signed flow changes."""
    step = [0.0] * (horizon + 1)
    for day, amount in diff:
        if 0 <= day <= horizon:
            step[day] += amount
    running = 0.0
    out = [0.0] * (horizon + 1)
    for d in range(horizon + 1):
        running += step[d]
        out[d] = running
    return out


def _shortfall_amount_days(path: list[float], buffer: float) -> float:
    total = 0.0
    for value in path:
        if value < buffer:
            total += buffer - value
    return total


def optimize_with_trace(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    config: OptimizerConfig = OptimizerConfig(),
) -> tuple[list[ActionDecision], OptimizerTrace]:
    """Timing-aware, multi-action, deficit-targeted greedy optimizer.

    1. Plan on ``quantile_payment_day(q)``; assume follow-ups succeed iff
       ``p >= q`` (a consistent risk posture).
    2. Follow-up pass: follow up a late invoice when its cost is at most the
       penalty value of the planned acceleration.
    3. Walk the planned path; at the first breach ``t*`` pick the financing
       candidate (invoice, source) whose cash arrives by ``t*`` at the lowest
       cost (or cost per rupee), and accept it only when its cost is at most
       ``lambda * reduction in planned shortfall amount-days``.
    4. Prune financing that does not lower the planned objective
       ``J = financing + follow-up cost + lambda * shortfall amount-days``.
    """
    horizon = scenario.horizon_days
    buffer = scenario.minimum_cash_buffer
    target = buffer * (1.0 + config.safety_margin_fraction)
    lam = config.shortfall_penalty_annual_rate / 365.0
    q = config.risk_quantile
    assume = scenario.follow_up_success_probability >= q

    planned_days = {i.invoice_id: quantile_payment_day(i, scenario, q) for i in invoices}
    by_id = {i.invoice_id: i for i in invoices}

    # Current action and effect per invoice.
    kinds: dict[str, tuple[str, str | None]] = {i.invoice_id: ("WAIT", None) for i in invoices}
    effects = {
        i.invoice_id: action_effect(i, "WAIT", None, scenario, planned_days[i.invoice_id], assume)
        for i in invoices
    }

    # 2. Follow-up pass.
    if config.use_follow_up and assume:
        c = scenario.follow_up_cost_per_invoice
        accel = scenario.follow_up_acceleration_days
        for invoice in invoices:
            planned = planned_days[invoice.invoice_id]
            gain_days = min(accel, planned - due_day(invoice, scenario))
            if gain_days > 0 and c <= invoice.amount * gain_days * lam:
                kinds[invoice.invoice_id] = ("FOLLOW_UP", None)
                effects[invoice.invoice_id] = action_effect(
                    invoice, "FOLLOW_UP", None, scenario, planned, assume
                )

    arrays = [[0.0] * (horizon + 1) for _ in range(6)]
    for effect in effects.values():
        add_flows(arrays, effect.flows, horizon)
    path = roll_forward(scenario.opening_cash, obligation_array(obligations, scenario), arrays)

    # Pre-compute financing candidates (planned days are fixed).
    tracker = FacilityTracker(scenario)
    candidates: list[tuple[str, str, str, list[tuple[int, float]], float, float]] = []
    # (invoice_id, kind, source, signed diff flows sorted by day, incremental cost, advance)
    for invoice in invoices:
        iid = invoice.invoice_id
        options: list[tuple[str, str]] = []
        if treds_feasible(invoice, scenario):
            options.append(("FINANCE_TREDS", "TReDS"))
        for source in ("OD", "OTHER"):
            if _offer(scenario, source) is not None:
                options.append(("FINANCE_OTHER", source))
        current = effects[iid]
        current_signed = _signed(current.flows)
        for kind, source in options:
            new = action_effect(invoice, kind, source, scenario, planned_days[iid], assume)
            diff = _signed(new.flows) + [(d, -a) for d, a in current_signed]
            diff.sort(key=lambda x: x[0])
            cost = new.total_cost - current.total_cost
            candidates.append((iid, kind, source, diff, cost, new.financed))

    pre_financing: dict[str, tuple[str, str | None]] = {}
    unresolved: list[int] = []
    iterations = 0
    cursor = 0
    sad = _shortfall_amount_days(path, target)

    while cursor <= horizon:
        t_star = next((t for t in range(cursor, horizon + 1) if path[t] < target - 1e-9), None)
        if t_star is None:
            break
        # Deltas at t_star do not depend on the path, only on t_star.
        scored: list[tuple[int, float, float]] = []  # (candidate index, delta, cost)
        for index, (iid, _kind, source, diff, cost, advance) in enumerate(candidates):
            if iid in pre_financing:
                continue
            delta = 0.0
            for day, amount in diff:
                if day > t_star:
                    break
                delta += amount
            if delta > 1e-9:
                scored.append((index, delta, cost))

        while True:
            iterations += 1
            need = target - path[t_star]
            if need <= 1e-9:
                break
            usable = [
                item
                for item in scored
                if candidates[item[0]][0] not in pre_financing
                and tracker.can_draw(candidates[item[0]][2], candidates[item[0]][5])
            ]
            if not usable:
                unresolved.append(t_star)
                break
            covering = [item for item in usable if item[1] >= need]
            if covering:
                chosen = min(covering, key=lambda x: (x[2], -x[1], x[0]))
            else:
                chosen = min(usable, key=lambda x: (x[2] / x[1], -x[1], x[0]))
            index, _delta, cost = chosen
            iid, kind, source, diff, _cost, advance = candidates[index]
            change = _path_change(diff, horizon)
            new_path = [a + b for a, b in zip(path, change)]
            new_sad = _shortfall_amount_days(new_path, target)
            if cost <= lam * (sad - new_sad):
                pre_financing[iid] = kinds[iid]
                kinds[iid] = (kind, source)
                tracker.draw(source, advance)
                path = new_path
                sad = new_sad
                continue
            unresolved.append(t_star)
            break
        cursor = t_star + 1

    # 4. Pruning: revert financing that does not lower the planned objective.
    def _effect_for(iid: str, kind: str, source: str | None):
        return action_effect(by_id[iid], kind, source, scenario, planned_days[iid], assume)

    financed_ids = sorted(
        pre_financing,
        key=lambda iid: (-_effect_for(iid, *kinds[iid]).total_cost, iid),
    )
    for iid in financed_ids:
        kind, source = kinds[iid]
        current = _effect_for(iid, kind, source)
        previous_kind, previous_source = pre_financing[iid]
        previous = _effect_for(iid, previous_kind, previous_source)
        diff = _signed(previous.flows) + [(d, -a) for d, a in _signed(current.flows)]
        new_path = [a + b for a, b in zip(path, _path_change(diff, horizon))]
        new_sad = _shortfall_amount_days(new_path, target)
        delta_j = (previous.total_cost - current.total_cost) + lam * (new_sad - sad)
        if delta_j <= 1e-9:
            kinds[iid] = (previous_kind, previous_source)
            tracker.release(source or "OD", current.financed)
            path = new_path
            sad = new_sad

    actions = [
        ActionDecision(
            invoice_id=i.invoice_id,
            action=kinds[i.invoice_id][0],
            financing_source=kinds[i.invoice_id][1],
        )
        for i in invoices
    ]

    # Trace from the exact simulator ledger (not the incrementally updated path).
    action_map = {a.invoice_id: a for a in actions}
    closing = planned_cash_path(invoices, obligations, scenario, action_map, planned_days, assume)
    financing_cost = 0.0
    follow_up_cost = 0.0
    for invoice in invoices:
        kind, source = kinds[invoice.invoice_id]
        effect = _effect_for(invoice.invoice_id, kind, source)
        financing_cost += effect.financing_cost
        follow_up_cost += effect.follow_up_cost
    shortfall_days = sum(1 for v in closing if v < buffer)
    shortfall_amount_days = _shortfall_amount_days(closing, buffer)
    trace = OptimizerTrace(
        planned_days=planned_days,
        planned_closing_cash=closing,
        planned_shortfall_days=shortfall_days,
        planned_shortfall_amount_days=shortfall_amount_days,
        financing_cost=financing_cost,
        follow_up_cost=follow_up_cost,
        objective_value=financing_cost + follow_up_cost + lam * shortfall_amount_days,
        unresolved_breach_days=sorted(set(unresolved)),
        iterations=iterations,
        assume_follow_up_success=assume,
        config=config,
    )
    return actions, trace


def make_optimizer(config: OptimizerConfig) -> PolicyFn:
    def optimizer(invoices, obligations, scenario):
        return optimize_with_trace(invoices, obligations, scenario, config)[0]

    optimizer.config = config  # type: ignore[attr-defined]
    return optimizer


def liquidity_cost_optimizer(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
) -> list[ActionDecision]:
    """Default optimizer v2 (the gate-calibrated ``CALIBRATED_OPTIMIZER_CONFIG``)."""
    return optimize_with_trace(invoices, obligations, scenario, CALIBRATED_OPTIMIZER_CONFIG)[0]


POLICIES: dict[str, PolicyFn] = {
    "wait": wait_policy,
    "follow_up_all": follow_up_all,
    "largest_first": largest_first,
    "earliest_due_first": earliest_due_first,
    "highest_delay_risk_first": highest_delay_risk_first,
    "cash_threshold": cash_threshold,
    "follow_up_plus_largest_first": follow_up_plus_largest_first,
    "optimizer": make_optimizer(CALIBRATED_OPTIMIZER_CONFIG),
    "optimizer_finance_only": make_optimizer(replace(CALIBRATED_OPTIMIZER_CONFIG, use_follow_up=False)),
}

OPTIMIZER_POLICIES = ("optimizer", "optimizer_finance_only")


# ---------------------------------------------------------------------------
# Over-financing comparators (implementation gate protocol v2)
# ---------------------------------------------------------------------------


def finance_all_feasible(invoices, obligations, scenario):
    """Naive over-financing comparator: finance every invoice the facilities allow.

    Visits invoices by amount descending (ties by ``invoice_id``) and finances
    each with :func:`choose_financing` (TReDS when feasible, else OD, else
    OTHER, within facility limits). No gap test. Gate protocol v2 only.
    """
    tracker = FacilityTracker(scenario)
    chosen: dict[str, ActionDecision] = {}
    for invoice in sorted(invoices, key=lambda i: (-i.amount, i.invoice_id)):
        action = choose_financing(invoice, scenario, tracker)
        if action is not None:
            chosen[invoice.invoice_id] = action
    return [
        chosen.get(i.invoice_id, ActionDecision(invoice_id=i.invoice_id, action="WAIT"))
        for i in invoices
    ]


def treds_all_feasible(invoices, obligations, scenario):
    """Naive over-financing comparator: TReDS on every TReDS-feasible invoice.

    Invoices are visited by amount descending (ties by ``invoice_id``) so a
    TReDS facility limit, if any, is consumed deterministically. No gap test.
    Gate protocol v2 only.
    """
    tracker = FacilityTracker(scenario)
    chosen: dict[str, ActionDecision] = {}
    if _offer(scenario, "TReDS") is not None:
        for invoice in sorted(invoices, key=lambda i: (-i.amount, i.invoice_id)):
            if not treds_feasible(invoice, scenario):
                continue
            advance = advance_amount(invoice, scenario, "TReDS")
            if tracker.can_draw("TReDS", advance):
                tracker.draw("TReDS", advance)
                chosen[invoice.invoice_id] = ActionDecision(
                    invoice_id=invoice.invoice_id, action="FINANCE_TREDS", financing_source="TReDS"
                )
    return [
        chosen.get(i.invoice_id, ActionDecision(invoice_id=i.invoice_id, action="WAIT"))
        for i in invoices
    ]


# Kept out of POLICIES on purpose: they are gate comparators, not recommendations.
OVERFINANCING_POLICIES: dict[str, PolicyFn] = {
    "finance_all_feasible": finance_all_feasible,
    "treds_all_feasible": treds_all_feasible,
}
