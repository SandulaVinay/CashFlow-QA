"""Tests for behaviour added while fixing the tester's findings (round 2)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException

from api.main import CompareRequest, EvidenceRequest, compare, evidence
from decision_lab.explain import Explanation, _checked, explain_with_llm, verify_grounded
from decision_lab.gate import quick_gate_config, render_gate_markdown, run_gate
from decision_lab.ingest import IngestionError, load_case_from_csv_texts, parse_financing_csv
from decision_lab.models import ActionDecision, FinancingOffer, Invoice, Obligation, Scenario
from decision_lab.policies import CALIBRATED_OPTIMIZER_CONFIG, POLICIES, OptimizerConfig
from decision_lab.report import build_evidence_response
from decision_lab.simulator import simulate

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 10, 1)


def _examples() -> list[str]:
    return [
        (ROOT / "examples" / f"{name}.csv").read_text(encoding="utf-8-sig")
        for name in ("receivables", "obligations", "financing", "settings")
    ]


def _invoice(iid="A", amount=500_000, due_in=30):
    return Invoice(
        invoice_id=iid, buyer_id="B", invoice_date=AS_OF - timedelta(days=10),
        due_date=AS_OF + timedelta(days=due_in), amount=amount,
        historical_avg_delay_days=0, historical_delay_std_days=0, historical_late_rate=0,
        history_invoice_count=10,
    )


def _scenario(**kw):
    values = dict(
        as_of_date=AS_OF, opening_cash=1_000_000, minimum_cash_buffer=0, horizon_days=45,
        financing_offers=[FinancingOffer(source="OD", annual_rate=0.14, fee_rate=0, advance_rate=1, max_amount=1e7)],
    )
    values.update(kw)
    return Scenario(**values)


def test_registered_optimizers_use_calibrated_config():
    assert CALIBRATED_OPTIMIZER_CONFIG == OptimizerConfig()
    assert POLICIES["optimizer"].config == CALIBRATED_OPTIMIZER_CONFIG  # type: ignore[attr-defined]
    finance_only = POLICIES["optimizer_finance_only"].config  # type: ignore[attr-defined]
    assert finance_only.shortfall_penalty_annual_rate == 1.0 and finance_only.risk_quantile == 0.75
    assert not finance_only.use_follow_up


@pytest.mark.parametrize("column, value", [("annual_rate", "11"), ("fee_rate", "2"), ("advance_rate", "85")])
def test_rates_above_one_are_rejected_with_a_fraction_hint(column, value):
    header = "source,annual_rate,fee_rate,advance_rate,max_amount\n"
    row = {"annual_rate": "0.11", "fee_rate": "0", "advance_rate": "0.85"}
    row[column] = value
    text = header + f"OD,{row['annual_rate']},{row['fee_rate']},{row['advance_rate']},100000\n"
    with pytest.raises(IngestionError) as info:
        parse_financing_csv(text)
    (error,) = info.value.errors
    assert error.startswith(f"financing.csv row 1: {column} '{value}'")
    assert "fraction such as" in error


def test_overdue_obligations_are_due_on_day_zero_with_warning():
    receivables, obligations, financing, settings = _examples()
    obligations += "2026-09-25,Supplier,\"2,00,000\"\n"
    invoices, parsed, scenario, warnings = load_case_from_csv_texts(receivables, obligations, financing, settings)
    assert any("before as_of_date" in w and "day 0" in w for w in warnings)
    overdue = Obligation(date=AS_OF - timedelta(days=6), category="Supplier", amount=200_000)
    s = _scenario()
    result = simulate([], [overdue], s, [], "wait")
    assert result.cash_curve[0].obligations == 200_000
    assert result.cash_curve[0].closing_cash == 800_000


def test_duplicate_invoice_ids_via_json_api_give_clear_400():
    s = _scenario()
    invoices = [_invoice("DUP"), _invoice("DUP", amount=100_000)]
    with pytest.raises(HTTPException) as info:
        compare(CompareRequest(invoices=invoices, obligations=[], scenario=s))
    assert info.value.status_code == 400 and "Duplicate invoice_id: DUP" in info.value.detail
    with pytest.raises(HTTPException) as info:
        evidence(EvidenceRequest(invoices=invoices, obligations=[], scenario=s))
    assert info.value.status_code == 400 and "Duplicate invoice_id" in info.value.detail
    with pytest.raises(ValueError, match="Duplicate invoice_id"):
        simulate(invoices, [], s, [], "wait")


def test_ending_cash_net_of_outstanding_financing():
    s = _scenario()
    action = [ActionDecision(invoice_id="A", action="FINANCE_OTHER", financing_source="OD")]
    m = simulate([_invoice()], [], s, action, "od", payment_days={"A": 60}).metrics
    assert m.outstanding_financing_at_horizon == 500_000
    assert m.ending_cash == pytest.approx(1_500_000)
    assert m.ending_cash_net_of_outstanding_financing == pytest.approx(1_000_000)
    paid = simulate([_invoice()], [], s, action, "od", payment_days={"A": 30}).metrics
    assert paid.ending_cash_net_of_outstanding_financing == pytest.approx(paid.ending_cash)


def test_template_fallback_never_raises():
    bad = Explanation(subject="X", text="Costs 12,345 today.", facts={"cost": 1.0})
    checked = _checked(bad, "Fallback for X.")
    assert not checked.grounded and checked.text == "Fallback for X."
    worse = _checked(bad, "Fallback with 777.")
    assert not worse.grounded and verify_grounded(worse.text, worse.facts) == []
    good = Explanation(subject="X", text="Costs 1 today.", facts={"cost": 1.0})
    assert _checked(good, "unused").grounded


def test_scaled_paraphrase_within_written_precision_is_accepted():
    base = Explanation(subject="A", text="TReDS costs ₹1,60,123.", facts={"cost": 160_123.0})
    assert not explain_with_llm(base, lambda p: "TReDS costs about 1.6 lakh rupees.").llm_rejected
    assert explain_with_llm(base, lambda p: "TReDS costs about 2 lakh rupees.").llm_rejected
    assert explain_with_llm(base, lambda p: "TReDS costs ₹1,60,123 on 2026-10-15.").llm_rejected


def test_wait_recommendation_has_no_added_cost():
    s = _scenario(minimum_cash_buffer=0)
    response = build_evidence_response([_invoice()], [], s, None, "wait")
    (explanation,) = response["explanations"]["invoices"]
    assert explanation["facts"]["cost"] == 0
    assert explanation["text"].endswith("at no added cost.")


def test_gate_markdown_flags_uninformative_ablation():
    result = run_gate(quick_gate_config())
    assert result.ablation_identical_portfolios == result.metadata["portfolio_count"]
    markdown = render_gate_markdown(result)
    assert "Follow-up not exercised in this gate (success probability below planning quantile); ablation is uninformative." in markdown
    assert "does not depend on follow-up" not in markdown


def test_write_decision_doc_requires_official_config_or_force(tmp_path, monkeypatch, capsys):
    import experiments.run_implementation_gate as cli

    protocol = tmp_path / "protocol.md"
    protocol.write_bytes(b"protocol\r\nv1\r\n")
    monkeypatch.setattr(cli, "PROTOCOL_PATH", protocol)
    monkeypatch.setattr(cli, "RESULT_PATH", tmp_path / "result.md")
    small = [
        "--portfolio-sizes", "30", "--portfolios-per-size", "1", "--realizations", "2",
        "--sensitivity-realizations", "1", "--sensitivity-shocks", "7", "--calibration-realizations", "2",
        "--risk-quantile-grid", "0.75", "--penalty-rate-grid", "1", "--bootstrap-resamples", "50",
        "--out-dir", str(tmp_path / "out"), "--write-decision-doc",
    ]
    assert cli.main(small) == 2
    assert "official protocol configuration" in capsys.readouterr().out
    assert not (tmp_path / "result.md").exists()
    assert cli.main([*small, "--force"]) == 0
    text = (tmp_path / "result.md").read_text(encoding="utf-8")
    assert "Decision:" in text
    # Protocol hash is line-ending invariant.
    lf = tmp_path / "lf.md"
    lf.write_bytes(b"protocol\nv1\n")
    assert cli.file_sha256(protocol) == cli.file_sha256(lf)
