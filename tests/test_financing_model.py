"""Hand calculations and invariants for financing-terms-v2 (WP1)."""

import random
from datetime import date, timedelta

import pytest

from decision_lab.behaviour import (
    due_day,
    follow_up_succeeds,
    quantile_payment_day,
    realized_payment_day,
)
from decision_lab.data import generate_demo
from decision_lab.models import ActionDecision, FinancingOffer, Invoice, Scenario
from decision_lab.simulator import (
    action_cash_flows,
    simulate,
    treds_feasible,
    treds_infeasible_reason,
)

AS_OF = date(2026, 10, 1)


def make_scenario(**overrides) -> Scenario:
    data = dict(
        as_of_date=AS_OF,
        opening_cash=1_000_000,
        minimum_cash_buffer=500_000,
        horizon_days=45,
        follow_up_acceleration_days=10,
        payment_delay_shock_days=0,
        seed=7,
        financing_offers=[
            FinancingOffer(
                source="TReDS",
                annual_rate=0.12,
                fee_rate=0.0,
                advance_rate=0.98,
                max_amount=10_000_000,
            ),
            FinancingOffer(
                source="OD",
                annual_rate=0.14,
                fee_rate=0.0,
                advance_rate=1.0,
                max_amount=10_000_000,
            ),
        ],
    )
    data.update(overrides)
    return Scenario(**data)


def make_invoice(invoice_id="INV-1", due_in=30, amount=1_000_000, **kwargs) -> Invoice:
    data = dict(
        invoice_id=invoice_id,
        buyer_id="B1",
        invoice_date=AS_OF - timedelta(days=10),
        due_date=AS_OF + timedelta(days=due_in),
        amount=amount,
        historical_avg_delay_days=10,
        historical_delay_std_days=3,
        historical_late_rate=0.8,
    )
    data.update(kwargs)
    return Invoice(**data)


def od(invoice_id: str) -> ActionDecision:
    return ActionDecision(invoice_id=invoice_id, action="FINANCE_OTHER", financing_source="OD")


def collection_day(result) -> int:
    days = [p.day for p in result.cash_curve if p.collections > 0]
    assert len(days) == 1
    return days[0]


def test_od_hand_calculation():
    s = make_scenario()
    invoice = make_invoice()
    result = simulate([invoice], [], s, [od("INV-1")], "od", payment_days={"INV-1": 40})

    interest = 1_000_000 * 0.14 * 40 / 365
    assert interest == pytest.approx(15_342.47, abs=0.01)
    assert result.cash_curve[0].closing_cash == pytest.approx(2_000_000)
    day40 = result.cash_curve[40]
    assert day40.collections == pytest.approx(1_000_000)
    assert day40.financing_repayment == pytest.approx(1_000_000)
    assert day40.financing_cost == pytest.approx(interest)
    assert result.metrics.ending_cash == pytest.approx(1_984_657.53, abs=0.01)
    assert result.metrics.financing_interest == pytest.approx(interest)
    assert result.metrics.residual_receivable == 0
    assert result.metrics.outstanding_financing_at_horizon == 0


def test_treds_cost_and_timing_independent_of_buyer_delay():
    s = make_scenario(horizon_days=90)
    invoice = make_invoice()
    action = [ActionDecision(invoice_id="INV-1", action="FINANCE_TREDS")]
    early = simulate([invoice], [], s, action, "t", payment_days={"INV-1": 35})
    late = simulate([invoice], [], s, action, "t", payment_days={"INV-1": 60})

    assert early.metrics.financing_cost == pytest.approx(late.metrics.financing_cost)
    assert early.metrics.financing_cost == pytest.approx(980_000 * 0.12 * 30 / 365)
    assert [p.closing_cash for p in early.cash_curve] == [
        p.closing_cash for p in late.cash_curve
    ]
    assert early.cash_curve[30].residual_release == pytest.approx(20_000)


def test_od_cost_increases_with_delay():
    s = make_scenario(horizon_days=90)
    invoice = make_invoice()
    costs = [
        simulate([invoice], [], s, [od("INV-1")], "od", payment_days={"INV-1": r}).metrics.financing_cost
        for r in (30, 40, 60)
    ]
    assert costs[0] < costs[1] < costs[2]


def test_od_after_horizon_reports_outstanding_and_accrued_interest():
    s = make_scenario(horizon_days=45)
    invoice = make_invoice()
    result = simulate([invoice], [], s, [od("INV-1")], "od", payment_days={"INV-1": 60})

    accrued = 1_000_000 * 0.14 * 45 / 365
    assert result.metrics.financing_interest == pytest.approx(accrued)
    assert result.metrics.financing_cost == pytest.approx(accrued)
    assert result.metrics.outstanding_financing_at_horizon == pytest.approx(1_000_000)
    # No day-60 flows inside the ledger; nothing is pulled forward.
    assert result.metrics.ending_cash == pytest.approx(2_000_000)
    assert all(p.financing_repayment == 0 for p in result.cash_curve)


def test_follow_up_never_before_due_date():
    s = make_scenario(horizon_days=60, follow_up_acceleration_days=10)
    invoice = make_invoice(due_in=20)
    action = [ActionDecision(invoice_id="INV-1", action="FOLLOW_UP")]
    assert collection_day(simulate([invoice], [], s, action, "f", payment_days={"INV-1": 25})) == 20
    assert collection_day(simulate([invoice], [], s, action, "f", payment_days={"INV-1": 40})) == 30
    # Already on time: follow-up cannot delay payment either.
    assert collection_day(simulate([invoice], [], s, action, "f", payment_days={"INV-1": 20})) == 20


def test_follow_up_matches_behaviour_reference():
    s = make_scenario(horizon_days=365, payment_delay_shock_days=3, follow_up_acceleration_days=7)
    rng = random.Random(123)
    for k in range(50):
        invoice = make_invoice(
            invoice_id=f"FU-{k}",
            due_in=rng.randint(-10, 60),
            historical_avg_delay_days=rng.uniform(0, 30),
            historical_delay_std_days=rng.uniform(0, 10),
            historical_late_rate=rng.uniform(0, 1),
        )
        base = realized_payment_day(invoice, s, random.Random(k), follow_up=False)
        reference = realized_payment_day(invoice, s, random.Random(k), follow_up=True)
        flows = action_cash_flows(
            invoice,
            ActionDecision(invoice_id=invoice.invoice_id, action="FOLLOW_UP"),
            s,
            base,
            True,
        )
        collections = [f.day for f in flows if f.kind == "collection"]
        assert collections == [reference]
        result = simulate(
            [invoice], [], s, [ActionDecision(invoice_id=invoice.invoice_id, action="FOLLOW_UP")],
            "f", payment_days={invoice.invoice_id: base},
        )
        assert collection_day(result) == reference


def test_follow_up_failure_keeps_day_but_charges_cost():
    s = make_scenario(
        horizon_days=60, follow_up_success_probability=0.0, follow_up_cost_per_invoice=1_000
    )
    invoice = make_invoice(due_in=20)
    assert not follow_up_succeeds(invoice, s)
    result = simulate(
        [invoice], [], s, [ActionDecision(invoice_id="INV-1", action="FOLLOW_UP")],
        "f", payment_days={"INV-1": 40},
    )
    assert collection_day(result) == 40
    assert result.cash_curve[0].follow_up_cost == 1_000
    assert result.cash_curve[0].closing_cash == pytest.approx(999_000)
    assert result.metrics.follow_up_cost == 1_000
    assert result.metrics.follow_up_invoice_count == 0
    assert result.metrics.accelerated_receivables == 0
    assert result.metrics.financing_cost == 0


def test_follow_up_success_override():
    invoice = make_invoice(due_in=20)
    action = [ActionDecision(invoice_id="INV-1", action="FOLLOW_UP")]
    never = make_scenario(horizon_days=60, follow_up_success_probability=0.0)
    always = make_scenario(horizon_days=60, follow_up_success_probability=1.0)
    days = {"INV-1": 40}

    assert collection_day(simulate([invoice], [], never, action, "f", days)) == 40
    assert collection_day(simulate([invoice], [], never, action, "f", days, follow_up_success=True)) == 30
    assert collection_day(simulate([invoice], [], never, action, "f", days, follow_up_success={"INV-1": True})) == 30
    assert collection_day(simulate([invoice], [], always, action, "f", days, follow_up_success=False)) == 40
    assert collection_day(simulate([invoice], [], always, action, "f", days, follow_up_success={})) == 30


def test_facility_limit_enforced():
    offers = [
        FinancingOffer(source="OD", annual_rate=0.14, fee_rate=0.0, advance_rate=1.0,
                       max_amount=10_000_000, facility_limit=1_000_000),
    ]
    s = make_scenario(financing_offers=offers)
    a = make_invoice("A", amount=600_000)
    b = make_invoice("B", amount=600_000)
    days = {"A": 30, "B": 30}
    simulate([a, b], [], s, [od("A")], "one", days)  # within the limit
    with pytest.raises(ValueError, match="Facility limit exceeded for source=OD"):
        simulate([a, b], [], s, [od("A"), od("B")], "two", days)


def test_overdue_invoice_not_treds_feasible():
    s = make_scenario()
    overdue = make_invoice("OVERDUE", due_in=-3)
    due_today = make_invoice("TODAY", due_in=0)
    for invoice in (overdue, due_today):
        assert due_day(invoice, s) == 0
        assert not treds_feasible(invoice, s)
        assert treds_infeasible_reason(invoice, s) == "due date not in the future"
        with pytest.raises(ValueError, match="not TReDS-feasible"):
            simulate([invoice], [], s,
                     [ActionDecision(invoice_id=invoice.invoice_id, action="FINANCE_TREDS")],
                     "t", {invoice.invoice_id: 5})
    ineligible = make_invoice("NO", eligible_for_treds=False)
    assert treds_infeasible_reason(ineligible, s) == "not TReDS-eligible"
    no_offer = make_scenario(financing_offers=[s.financing_offers[1]])
    assert treds_infeasible_reason(make_invoice(), no_offer) == "no TReDS offer"


def _mixed_demo_case():
    invoices, obligations, s = generate_demo(42)
    s = s.model_copy(update={"follow_up_success_probability": 0.5, "follow_up_cost_per_invoice": 2_500})
    actions = []
    for k, invoice in enumerate(invoices):
        kind = ["WAIT", "FOLLOW_UP", "FINANCE_TREDS", "FINANCE_OTHER"][k % 4]
        if kind == "FINANCE_TREDS" and not treds_feasible(invoice, s):
            kind = "WAIT"
        actions.append(
            ActionDecision(
                invoice_id=invoice.invoice_id,
                action=kind,
                financing_source="OD" if kind == "FINANCE_OTHER" else None,
            )
        )
    return invoices, obligations, s, actions


def test_metrics_only_path_matches_full_path():
    invoices, obligations, s, actions = _mixed_demo_case()
    full = simulate(invoices, obligations, s, actions, "mixed")
    fast = simulate(invoices, obligations, s, actions, "mixed", include_cash_curve=False)
    assert fast.cash_curve == []
    assert full.metrics == fast.metrics
    assert full.metrics.follow_up_cost > 0
    assert full.metrics.financed_invoice_count > 0


def test_cash_roll_forward_identity():
    invoices, obligations, s, actions = _mixed_demo_case()
    result = simulate(invoices, obligations, s, actions, "mixed")
    previous_closing = s.opening_cash
    for point in result.cash_curve:
        assert point.opening_cash == pytest.approx(previous_closing)
        expected = (
            point.opening_cash
            + point.collections
            + point.residual_release
            + point.financing_inflow
            - point.obligations
            - point.financing_cost
            - point.financing_repayment
            - point.follow_up_cost
        )
        assert point.closing_cash == pytest.approx(expected)
        previous_closing = point.closing_cash


def test_quantile_payment_day_properties():
    s = make_scenario()
    invoice = make_invoice(due_in=10, historical_late_rate=0.5,
                           historical_avg_delay_days=20, historical_delay_std_days=5)
    assert quantile_payment_day(invoice, s, 0.4) == 10  # on-time mass
    assert quantile_payment_day(invoice, s, 0.75) == 30  # median of the late draw
    days = [quantile_payment_day(invoice, s, q) for q in (0.5, 0.6, 0.75, 0.9, 0.99)]
    assert days == sorted(days)
    shocked = s.model_copy(update={"payment_delay_shock_days": 4})
    assert quantile_payment_day(invoice, shocked, 0.75) == 34
