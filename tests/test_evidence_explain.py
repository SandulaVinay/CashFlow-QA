"""Evidence table, counterfactuals and grounded explanations (WP5, WP6)."""

from datetime import date, timedelta

import pytest

from decision_lab.behaviour import expected_payment_day
from decision_lab.data import generate_demo, generate_gate_portfolio
from decision_lab.engine import compare_policies
from decision_lab.evidence import action_evidence_table, invoice_counterfactuals
from decision_lab.explain import (
    Explanation,
    assess_evidence,
    explain_invoice_action,
    explain_policy_comparison,
    explain_with_llm,
    numbers_in_text,
    verify_grounded,
)
from decision_lab.models import ActionDecision, FinancingOffer, Invoice, Scenario
from decision_lab.policies import optimize_with_trace
from decision_lab.simulator import simulate

AS_OF = date(2026, 10, 1)


def test_evidence_table_rows_on_demo():
    invoices, obligations, s = generate_demo(42)
    rows = action_evidence_table(invoices, obligations, s)
    assert [r.action for r in rows] == ["WAIT", "FOLLOW_UP", "FINANCE_TREDS", "FINANCE_OTHER"]
    assert [r.label for r in rows] == ["Wait", "Follow-up", "TReDS", "OD"]
    wait = rows[0]
    assert wait.financing_cost == 0 and wait.follow_up_cost == 0
    treds = rows[2]
    assert treds.skipped_reasons == {"not TReDS-eligible": 1}
    assert treds.applied_invoice_count == len(invoices) - 1
    od = rows[3]
    od_offer = next(o for o in s.financing_offers if o.source == "OD")
    advances = sum(min(i.amount * od_offer.advance_rate, od_offer.max_amount) for i in invoices)
    assert od.receivables_accelerated == pytest.approx(advances)
    assert od.financed_amount == pytest.approx(advances)


def hand_case(od_limit=None):
    s = Scenario(
        as_of_date=AS_OF, opening_cash=1_000_000, minimum_cash_buffer=800_000, horizon_days=60, seed=3,
        financing_offers=[
            FinancingOffer(source="TReDS", annual_rate=0.12, fee_rate=0.0, advance_rate=1.0, max_amount=1e7),
            FinancingOffer(source="OD", annual_rate=0.14, fee_rate=0.0, advance_rate=1.0, max_amount=1e7,
                           facility_limit=od_limit),
        ],
    )

    def inv(iid, due_in, amount):
        return Invoice(
            invoice_id=iid, buyer_id="B1", invoice_date=AS_OF - timedelta(days=5),
            due_date=AS_OF + timedelta(days=due_in), amount=amount,
            historical_avg_delay_days=0, historical_delay_std_days=0, historical_late_rate=0,
            history_invoice_count=20,
        )

    from decision_lab.models import Obligation
    invoices = [inv("A", 30, 500_000), inv("B", 40, 400_000)]
    obligations = [Obligation(date=AS_OF + timedelta(days=10), category="Payroll", amount=600_000)]
    return invoices, obligations, s


def test_counterfactual_wait_to_treds_hand_case():
    invoices, obligations, s = hand_case()
    base = [ActionDecision(invoice_id="A", action="WAIT"), ActionDecision(invoice_id="B", action="WAIT")]
    (cf,) = invoice_counterfactuals(invoices, obligations, s, base, invoice_ids=["A"])
    treds = cf.outcome_for("FINANCE_TREDS")
    discount = 500_000 * 0.12 * 30 / 365
    assert treds.feasible
    assert treds.delta_total_cost == pytest.approx(discount)
    days = {i.invoice_id: expected_payment_day(i, s) for i in invoices}
    direct_base = simulate(invoices, obligations, s, base, "b", payment_days=days).metrics
    direct = simulate(
        invoices, obligations, s,
        [ActionDecision(invoice_id="A", action="FINANCE_TREDS"), base[1]], "t", payment_days=days,
    ).metrics
    assert treds.delta_minimum_cash == pytest.approx(direct.minimum_cash - direct_base.minimum_cash)
    assert treds.minimum_cash == pytest.approx(direct.minimum_cash)
    assert cf.outcome_for("WAIT").delta_total_cost == 0


def test_exhausted_od_facility_is_flagged_infeasible():
    invoices, obligations, s = hand_case(od_limit=500_000)
    base = [
        ActionDecision(invoice_id="A", action="FINANCE_OTHER", financing_source="OD"),
        ActionDecision(invoice_id="B", action="WAIT"),
    ]
    (cf,) = invoice_counterfactuals(invoices, obligations, s, base, invoice_ids=["B"])
    od = cf.outcome_for("FINANCE_OTHER", "OD")
    assert not od.feasible
    assert od.infeasible_reason == "OD facility exhausted"
    rows = action_evidence_table(invoices, obligations, s)
    assert rows[3].skipped_reasons == {"OD facility exhausted": 1}
    assert rows[3].applied_invoice_count == 1


def _explanations_for(invoices, obligations, s):
    actions, trace = optimize_with_trace(invoices, obligations, s)
    cfs = invoice_counterfactuals(
        invoices, obligations, s, actions,
        payment_days=trace.planned_days, follow_up_success=trace.assume_follow_up_success,
    )
    by_id = {i.invoice_id: i for i in invoices}
    out = [explain_invoice_action(cf, by_id[cf.invoice_id], s, trace.planned_days[cf.invoice_id]) for cf in cfs]
    out.append(explain_policy_comparison(compare_policies(invoices, obligations, s), invoices, s))
    return out, cfs


def test_every_template_number_is_grounded():
    for case in (generate_demo(42), generate_gate_portfolio(2024, 80)):
        explanations, _ = _explanations_for(*case)
        assert explanations
        for explanation in explanations:
            assert verify_grounded(explanation.text, explanation.facts) == [], explanation.text
            assert explanation.grounded, explanation.text  # not the number-free fallback
            assert numbers_in_text(explanation.text), explanation.text
            assert explanation.source == "template"


def test_insufficient_history_text():
    invoices, obligations, s = hand_case()
    thin = invoices[0].model_copy(update={"history_invoice_count": 2})
    assert assess_evidence(thin).status == "insufficient"
    assert assess_evidence(invoices[0]).status == "sufficient"
    assert assess_evidence(thin.model_copy(update={"history_invoice_count": None})).status == "insufficient"
    base = [ActionDecision(invoice_id="A", action="WAIT"), ActionDecision(invoice_id="B", action="WAIT")]
    (cf,) = invoice_counterfactuals([thin, invoices[1]], obligations, s, base, invoice_ids=["A"])
    explanation = explain_invoice_action(cf, thin, s, planned_day=30)
    assert explanation.text.startswith("Insufficient evidence")
    assert explanation.facts["history_invoice_count"] == 2
    assert explanation.facts["min_history"] == 5
    assert verify_grounded(explanation.text, explanation.facts) == []

    unknown = thin.model_copy(update={"history_invoice_count": None})
    text = explain_invoice_action(cf, unknown, s, planned_day=30).text
    assert text.startswith("Insufficient evidence")


def test_policy_comparison_flags_thin_history_value():
    invoices, obligations, s = generate_demo(42)  # demo invoices carry no history count
    explanation = explain_policy_comparison(compare_policies(invoices, obligations, s), invoices, s)
    assert explanation.text.startswith("Insufficient evidence")


def test_numbers_in_text_ignores_ids_and_dates():
    text = "INV-006 due 2026-10-15 costs ₹1,00,000 and -2,500.5 over 30 days"
    assert numbers_in_text(text) == [100000.0, -2500.5, 30.0]


def _sample_explanation() -> Explanation:
    invoices, obligations, s = hand_case()
    base = [ActionDecision(invoice_id="A", action="FINANCE_TREDS"), ActionDecision(invoice_id="B", action="WAIT")]
    (cf,) = invoice_counterfactuals(invoices, obligations, s, base, invoice_ids=["A"])
    return explain_invoice_action(cf, invoices[0], s, planned_day=30)


def test_llm_with_invented_number_is_rejected():
    base = _sample_explanation()
    result = explain_with_llm(base, lambda prompt: "Finance it now; it costs ₹99,999.")
    assert result.llm_rejected and result.source == "template" and result.text == base.text

    def broken(prompt):
        raise RuntimeError("timeout")

    assert explain_with_llm(base, broken).llm_rejected


def test_llm_paraphrase_with_same_numbers_is_accepted():
    base = _sample_explanation()
    sentences = base.text.split(". ")
    paraphrase = "In short: " + ". ".join(reversed(sentences))
    seen = {}

    def fake(prompt):
        seen["prompt"] = prompt
        return paraphrase

    result = explain_with_llm(base, fake)
    assert not result.llm_rejected
    assert result.source == "llm"
    assert result.text == paraphrase.strip()
    assert "Use only these numbers" in seen["prompt"]


def test_facts_equal_engine_values():
    invoices, obligations, s = hand_case()
    base = [ActionDecision(invoice_id="A", action="FINANCE_TREDS"), ActionDecision(invoice_id="B", action="WAIT")]
    days = {i.invoice_id: expected_payment_day(i, s) for i in invoices}
    (cf,) = invoice_counterfactuals(invoices, obligations, s, base, invoice_ids=["A"])
    explanation = explain_invoice_action(cf, invoices[0], s, planned_day=days["A"])
    direct = simulate(invoices, obligations, s, base, "x", payment_days=days).metrics
    wait = simulate(invoices, obligations, s, [], "w", payment_days=days).metrics
    assert explanation.facts["minimum_cash"] == direct.minimum_cash
    assert explanation.facts["shortfall_days"] == direct.cash_shortfall_days
    assert explanation.facts["cost"] == direct.financing_cost + direct.follow_up_cost
    assert explanation.facts["wait_minimum_cash"] == wait.minimum_cash
    assert explanation.facts["wait_shortfall_days"] == wait.cash_shortfall_days
