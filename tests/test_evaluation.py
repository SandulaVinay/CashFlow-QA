"""Evaluation module tests (WP3)."""

from datetime import date, timedelta

import pytest

from decision_lab.data import generate_gate_portfolio
from decision_lab.evaluation import (
    decision_stability,
    evaluate_on_realization,
    realization_seed,
    sample_realization,
)
from decision_lab.models import ActionDecision, FinancingOffer, Invoice, Obligation, Scenario
from decision_lab.policies import POLICIES

AS_OF = date(2026, 10, 1)


def toy_case():
    s = Scenario(
        as_of_date=AS_OF,
        opening_cash=1_000_000,
        minimum_cash_buffer=500_000,
        horizon_days=60,
        seed=1,
        financing_offers=[
            FinancingOffer(source="TReDS", annual_rate=0.12, fee_rate=0.0,
                           advance_rate=1.0, max_amount=10_000_000),
        ],
    )
    invoice = Invoice(
        invoice_id="A", buyer_id="B1", invoice_date=AS_OF - timedelta(days=20),
        due_date=AS_OF + timedelta(days=40), amount=1_000_000,
        historical_avg_delay_days=0, historical_delay_std_days=0, historical_late_rate=0,
    )
    obligations = [Obligation(date=AS_OF + timedelta(days=10), category="Supplier", amount=700_000)]
    return [invoice], obligations, s


def test_unnecessary_financing_and_liquidity_gained_hand_case():
    invoices, obligations, s = toy_case()
    actions = {
        "wait": [],
        "treds": [ActionDecision(invoice_id="A", action="FINANCE_TREDS")],
    }
    out = evaluate_on_realization(invoices, obligations, s, {"A": 40}, actions)

    wait = out["wait"]
    assert wait.minimum_cash == pytest.approx(300_000)
    assert wait.shortfall_days == 30  # days 10..39
    assert wait.unnecessary_financing_amount == 0
    assert wait.liquidity_gained == 0

    treds = out["treds"]
    cost = 1_000_000 * 0.12 * 40 / 365
    assert treds.financing_cost == pytest.approx(cost)
    assert treds.total_action_cost == pytest.approx(cost)
    assert treds.financed_amount == pytest.approx(1_000_000)
    # WAIT gap = 500,000 - 300,000 = 200,000, so 800,000 was not needed.
    assert treds.unnecessary_financing_amount == pytest.approx(800_000)
    assert treds.unnecessary_financing_cost == pytest.approx(cost * 0.8)
    assert treds.minimum_cash == pytest.approx(2_000_000 - cost - 700_000)
    assert treds.liquidity_gained == pytest.approx(2_000_000 - cost - 700_000 - 300_000)
    assert treds.shortfall_days == 0


def test_realization_seed_formula():
    assert realization_seed(20261201, 3, 7) == 20261201 * 1_000_003 + 3 * 10_007 + 7


def test_sample_realization_is_deterministic_and_shocks_only_selected_buyers():
    invoices, _, s = generate_gate_portfolio(123, 120)
    seed = realization_seed(5, 0, 1)
    first = sample_realization(invoices, s, seed, 0.5, (7, 30))
    second = sample_realization(invoices, s, seed, 0.5, (7, 30))
    assert first[1] == second[1]
    assert first[0].seed == seed

    _, unshocked = sample_realization(invoices, s, seed, 0.0)
    shift_by_buyer: dict[str, set[int]] = {}
    for invoice in invoices:
        shift = first[1][invoice.invoice_id] - unshocked[invoice.invoice_id]
        shift_by_buyer.setdefault(invoice.buyer_id, set()).add(shift)
    shocked = {b for b, shifts in shift_by_buyer.items() if shifts != {0}}
    assert shocked, "expected at least one shocked buyer at p=0.5"
    assert len(shocked) < len(shift_by_buyer)
    for buyer, shifts in shift_by_buyer.items():
        assert len(shifts) == 1  # one shock per buyer
        (shift,) = shifts
        assert shift == 0 or 7 <= shift <= 30

    _, extra = sample_realization(invoices, s, seed, 0.0, extra_shock_days=15)
    assert all(extra[i.invoice_id] == unshocked[i.invoice_id] + 15 for i in invoices)


def test_wait_stability_is_one():
    invoices, obligations, s = generate_gate_portfolio(321, 80)
    assert decision_stability(POLICIES["wait"], invoices, obligations, s) == 1.0
    value = decision_stability(POLICIES["optimizer"], invoices, obligations, s)
    assert 0.0 <= value <= 1.0
