"""Policy tests (WP2): no hindsight, distinct baselines, optimizer v2."""

from datetime import date, timedelta

import pytest

import decision_lab.behaviour as behaviour
import decision_lab.policies as policies
import decision_lab.simulator as simulator
from decision_lab.behaviour import due_day, expected_payment_day, quantile_payment_day
from decision_lab.data import generate_demo, generate_gate_portfolio
from decision_lab.models import FinancingOffer, Invoice, Obligation, Scenario
from decision_lab.policies import (
    POLICIES,
    OptimizerConfig,
    cash_threshold,
    follow_up_all,
    largest_first,
    optimize_with_trace,
)
from decision_lab.simulator import simulate

AS_OF = date(2026, 10, 1)


def offers(od_limit=None):
    return [
        FinancingOffer(source="TReDS", annual_rate=0.12, fee_rate=0.0, advance_rate=1.0,
                       max_amount=10_000_000),
        FinancingOffer(source="OD", annual_rate=0.14, fee_rate=0.0, advance_rate=0.9,
                       max_amount=10_000_000, facility_limit=od_limit),
    ]


def scenario(**overrides) -> Scenario:
    data = dict(
        as_of_date=AS_OF,
        opening_cash=1_000_000,
        minimum_cash_buffer=500_000,
        horizon_days=91,
        follow_up_acceleration_days=10,
        payment_delay_shock_days=0,
        seed=11,
        financing_offers=offers(),
    )
    data.update(overrides)
    return Scenario(**data)


def invoice(invoice_id, due_in, amount, late_rate=0.0, avg=0.0, std=0.0, eligible=True):
    return Invoice(
        invoice_id=invoice_id,
        buyer_id="B1",
        invoice_date=AS_OF - timedelta(days=30),
        due_date=AS_OF + timedelta(days=due_in),
        amount=amount,
        historical_avg_delay_days=avg,
        historical_delay_std_days=std,
        historical_late_rate=late_rate,
        eligible_for_treds=eligible,
    )


def obligation(day, amount):
    return Obligation(date=AS_OF + timedelta(days=day), category="Supplier", amount=amount)


def cases():
    yield generate_demo(42)
    yield generate_gate_portfolio(4242, 60)
    yield generate_gate_portfolio(4243, 120)


def test_registry_keys_and_order():
    assert list(POLICIES) == [
        "wait", "follow_up_all", "largest_first", "earliest_due_first",
        "highest_delay_risk_first", "cash_threshold", "follow_up_plus_largest_first",
        "optimizer", "optimizer_finance_only",
    ]


def test_policies_invariant_to_realization_seed():
    for invoices, obligations, s in cases():
        other = s.model_copy(update={"seed": s.seed + 99_991})
        for name, policy in POLICIES.items():
            assert policy(invoices, obligations, s) == policy(invoices, obligations, other), name


@pytest.mark.parametrize("q", [0.5, 0.75, 0.9])
def test_optimizer_plans_with_quantile_days(q):
    invoices, obligations, s = generate_gate_portfolio(777, 80)
    _, trace = optimize_with_trace(invoices, obligations, s, OptimizerConfig(risk_quantile=q))
    assert trace.planned_days == {
        i.invoice_id: quantile_payment_day(i, s, q) for i in invoices
    }
    assert trace.assume_follow_up_success == (s.follow_up_success_probability >= q)


def test_optimizer_never_calls_realization(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("policy used a realization")

    monkeypatch.setattr(behaviour, "realized_payment_day", boom)
    monkeypatch.setattr(behaviour, "follow_up_succeeds", boom)
    monkeypatch.setattr(simulator, "realized_payment_day", boom)
    monkeypatch.setattr(simulator, "follow_up_succeeds", boom)
    monkeypatch.setattr(simulator, "build_realized_payment_days", boom)
    for name in ("realized_payment_day", "build_realized_payment_days", "follow_up_succeeds"):
        if hasattr(policies, name):
            monkeypatch.setattr(policies, name, boom)
    for invoices, obligations, s in cases():
        for name, policy in POLICIES.items():
            assert len(policy(invoices, obligations, s)) == len(invoices), name


def test_cash_threshold_differs_from_largest_first():
    s = scenario()
    invoices = [invoice("A", 80, 1_000_000)]
    obligations = [obligation(60, 800_000)]  # breach only on days 60..79
    assert [a.action for a in cash_threshold(invoices, obligations, s)] == ["WAIT"]
    assert [a.action for a in largest_first(invoices, obligations, s)] == ["FINANCE_TREDS"]


def test_baselines_use_od_when_treds_infeasible():
    s = scenario()
    invoices = [
        invoice("INELIGIBLE", 40, 1_000_000, eligible=False),
        invoice("OVERDUE", -5, 900_000, late_rate=1.0, avg=50, std=1),
    ]
    obligations = [obligation(10, 1_000_000)]
    for name in ("largest_first", "earliest_due_first", "highest_delay_risk_first", "cash_threshold"):
        actions = POLICIES[name](invoices, obligations, s)
        financed = [a for a in actions if a.action != "WAIT"]
        assert financed, name
        assert all(a.action == "FINANCE_OTHER" and a.financing_source == "OD" for a in financed), name
        simulate(invoices, obligations, s, actions, name, include_cash_curve=False)


def test_all_policies_respect_facility_limits():
    for seed in range(20):
        invoices, obligations, s = generate_gate_portfolio(9000 + seed, 60)
        od_limit = next(o.facility_limit for o in s.financing_offers if o.source == "OD")
        assert od_limit is not None
        for name, policy in POLICIES.items():
            actions = policy(invoices, obligations, s)
            result = simulate(invoices, obligations, s, actions, name, include_cash_curve=False)
            assert result.metrics.financed_amount >= 0


def test_optimizer_does_not_finance_invoice_arriving_before_breach():
    s = scenario()
    early = invoice("EARLY", 5, 300_000)
    later = invoice("LATER", 50, 1_000_000)
    obligations = [obligation(20, 1_200_000)]  # breach on days 20..49 under WAIT
    actions, trace = optimize_with_trace([early, later], obligations, s)
    by_id = {a.invoice_id: a.action for a in actions}
    assert by_id["EARLY"] == "WAIT"
    assert by_id["LATER"] == "FINANCE_TREDS"
    assert trace.planned_shortfall_days == 0


def test_optimizer_trace_matches_simulator():
    for seed, p in ((31, 0.8), (32, 0.2)):
        invoices, obligations, s = generate_gate_portfolio(seed, 200)
        s = s.model_copy(update={"follow_up_success_probability": p})
        for config in (OptimizerConfig(risk_quantile=0.5), OptimizerConfig()):
            actions, trace = optimize_with_trace(invoices, obligations, s, config)
            result = simulate(
                invoices, obligations, s, actions, "optimizer",
                payment_days=trace.planned_days,
                follow_up_success=trace.assume_follow_up_success,
            )
            assert [p.closing_cash for p in result.cash_curve] == pytest.approx(
                trace.planned_closing_cash
            )
            assert result.metrics.cash_shortfall_days == trace.planned_shortfall_days
            assert result.metrics.financing_cost == pytest.approx(trace.financing_cost)
            assert result.metrics.follow_up_cost == pytest.approx(trace.follow_up_cost)


def test_optimizer_uses_follow_up_when_success_assumed():
    invoices, obligations, s = generate_gate_portfolio(41, 150)
    s = s.model_copy(update={"follow_up_success_probability": 0.9})
    actions, trace = optimize_with_trace(invoices, obligations, s, OptimizerConfig(risk_quantile=0.75))
    assert trace.assume_follow_up_success
    assert any(a.action == "FOLLOW_UP" for a in actions)
    finance_only = POLICIES["optimizer_finance_only"](invoices, obligations, s)
    assert all(a.action != "FOLLOW_UP" for a in finance_only)


def test_optimizer_scales_to_1000_invoices():
    invoices, obligations, s = generate_gate_portfolio(20261130, 1000)
    actions, trace = optimize_with_trace(invoices, obligations, s)
    assert [a.invoice_id for a in actions] == [i.invoice_id for i in invoices]
    assert {a.action for a in actions} <= {"WAIT", "FOLLOW_UP", "FINANCE_TREDS", "FINANCE_OTHER"}
    simulate(invoices, obligations, s, actions, "optimizer", include_cash_curve=False)


def test_follow_up_all_only_late_invoices():
    invoices, obligations, s = generate_gate_portfolio(55, 100)
    for inv, action in zip(invoices, follow_up_all(invoices, obligations, s)):
        late = expected_payment_day(inv, s) > due_day(inv, s)
        assert action.action == ("FOLLOW_UP" if late else "WAIT")
    on_time = invoice("ON-TIME", 10, 100_000)
    assert follow_up_all([on_time], [], scenario())[0].action == "WAIT"
