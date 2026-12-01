"""Tester edge cases: uncovered behaviour and regression tests for fixed bugs."""

from __future__ import annotations

import importlib
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from decision_lab.data import generate_gate_portfolio
from decision_lab.engine import compare_policies
from decision_lab.explain import Explanation, explain_with_llm
from decision_lab.ingest import IngestionError, load_case_from_csv_texts, parse_receivables_csv
from decision_lab.models import ActionDecision, FinancingOffer, Invoice, Obligation, Scenario
from decision_lab.policies import POLICIES, optimize_with_trace
from decision_lab.report import build_evidence_response
from decision_lab.simulator import simulate

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 10, 1)
TREDS = FinancingOffer(source="TReDS", annual_rate=0.12, fee_rate=0.0, advance_rate=0.98, max_amount=5e6)
OD = FinancingOffer(
    source="OD", annual_rate=0.14, fee_rate=0.0, advance_rate=0.85, max_amount=5e6, facility_limit=1e6
)
RECEIVABLES_HEADER = "invoice_id,buyer_id,invoice_date,due_date,amount,eligible_for_treds,actual_payment_date\n"


def _invoice(iid: str, amount: float, due_in: int, *, eligible: bool = True, buyer: str = "B", history: int | None = 10):
    return Invoice(
        invoice_id=iid,
        buyer_id=buyer,
        invoice_date=AS_OF - timedelta(days=30),
        due_date=AS_OF + timedelta(days=due_in),
        amount=amount,
        historical_avg_delay_days=15,
        historical_delay_std_days=5,
        historical_late_rate=0.3,
        eligible_for_treds=eligible,
        history_invoice_count=history,
    )


def _scenario(offers=(TREDS, OD), horizon: int = 91, **kw) -> Scenario:
    values = {"opening_cash": 100_000, "minimum_cash_buffer": 200_000}
    values.update(kw)
    return Scenario(as_of_date=AS_OF, horizon_days=horizon, financing_offers=list(offers), **values)


OBLIGATIONS = [
    Obligation(date=AS_OF + timedelta(days=d), category="x", amount=500_000) for d in (5, 20, 40)
]
INVOICES = [_invoice(f"I{k}", 300_000 + 10_000 * k, 10 + 5 * k) for k in range(8)]


def _examples() -> tuple[str, str, str, str]:
    read = lambda name: (ROOT / "examples" / name).read_text(encoding="utf-8-sig")  # noqa: E731
    return read("receivables.csv"), read("obligations.csv"), read("financing.csv"), read("settings.csv")


# ---------------------------------------------------------------------------
# Uncovered behaviour that works (regression guards)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "invoices, scenario",
    [
        ([], _scenario()),  # zero invoices
        ([_invoice(f"I{k}", 300_000, 10 + k, eligible=False) for k in range(5)], _scenario()),  # none TReDS-eligible
        (INVOICES, _scenario(offers=(TREDS,))),  # no OD offer
        (INVOICES, _scenario(offers=())),  # no offers at all
        ([_invoice(f"I{k}", 300_000, -k) for k in range(5)], _scenario()),  # all overdue / due today
        (INVOICES, _scenario(horizon=1)),  # horizon 1
    ],
    ids=["zero-invoices", "all-ineligible", "no-od", "no-offers", "all-overdue", "horizon-1"],
)
def test_every_policy_and_evidence_response_survive_degenerate_inputs(invoices, scenario):
    results = compare_policies(invoices, OBLIGATIONS, scenario)
    assert [r.policy for r in results] == list(POLICIES)
    response = build_evidence_response(invoices, OBLIGATIONS, scenario, None, "optimizer")
    json.dumps(response, allow_nan=False)  # strict JSON (what the API returns)
    assert [row["label"] for row in response["action_evidence_table"]] == ["Wait", "Follow-up", "TReDS", "OD"]
    for r in results:
        for action in r.actions:
            if action.action == "FINANCE_TREDS":
                inv = next(i for i in invoices if i.invoice_id == action.invoice_id)
                assert inv.eligible_for_treds and inv.due_date > scenario.as_of_date


def test_no_offers_evidence_rows_report_reasons():
    rows = build_evidence_response(INVOICES, OBLIGATIONS, _scenario(offers=()), None, "wait")["action_evidence_table"]
    assert rows[2]["skipped_reasons"] == {"no TReDS offer": len(INVOICES)}
    assert rows[3]["skipped_reasons"] == {"no OD offer": len(INVOICES)}


def test_huge_amounts_stay_finite_and_grounded():
    big = [_invoice(f"I{k}", 1e15, 10 + k) for k in range(3)]
    treds = FinancingOffer(source="TReDS", annual_rate=0.1, fee_rate=0, advance_rate=1, max_amount=1e16)
    scenario = _scenario(offers=(treds,), opening_cash=0, minimum_cash_buffer=1e12)
    obligations = [Obligation(date=AS_OF + timedelta(days=3), category="x", amount=5e15)]
    response = build_evidence_response(big, obligations, scenario, None, "optimizer")
    json.dumps(response, allow_nan=False)


def test_optimizer_is_deterministic_seed_and_order_invariant():
    invoices, obligations, scenario = generate_gate_portfolio(7, 200)
    a1, t1 = optimize_with_trace(invoices, obligations, scenario)
    a2, t2 = optimize_with_trace(invoices, obligations, scenario)
    a3, _ = optimize_with_trace(invoices, obligations, scenario.model_copy(update={"seed": 999}))
    a4, _ = optimize_with_trace(list(reversed(invoices)), obligations, scenario)
    assert a1 == a2 and t1 == t2 and a1 == a3
    key = lambda acts: sorted((a.invoice_id, a.action, a.financing_source or "") for a in acts)  # noqa: E731
    assert key(a1) == key(a4)


def test_payment_after_as_of_never_reaches_history():
    text = (
        RECEIVABLES_HEADER
        + "H1,B,2026-06-01,2026-07-01,100,true,2026-07-11\n"
        + "X,B,2026-09-01,2026-09-20,100,true,2026-11-30\n"
    )
    invoices, warnings = parse_receivables_csv(text, AS_OF)
    assert [i.invoice_id for i in invoices] == ["X"]
    assert invoices[0].history_invoice_count == 1  # only H1, not X's future payment
    assert any("leakage" in w for w in warnings)


def test_duplicate_invoice_ids_in_csv_are_rejected_with_row_numbers():
    text = RECEIVABLES_HEADER + "X,B,2026-09-01,2026-10-20,100,true,\nX,B,2026-09-02,2026-10-21,200,true,\n"
    with pytest.raises(IngestionError) as info:
        parse_receivables_csv(text, AS_OF)
    assert info.value.errors == ["receivables.csv row 2: duplicate invoice_id 'X' (first seen in row 1)"]


def test_od_past_horizon_ledger_excludes_interest_but_metrics_include_it():
    """Documented contract (financing-model-assumptions.md): ending cash is inflated by the outstanding advance."""
    od = FinancingOffer(source="OD", annual_rate=0.14, fee_rate=0.0, advance_rate=1.0, max_amount=5e6)
    inv = _invoice("O1", 1_000_000, 30)
    scenario = _scenario(offers=(od,), horizon=45, opening_cash=1_000_000, minimum_cash_buffer=0)
    action = [ActionDecision(invoice_id="O1", action="FINANCE_OTHER", financing_source="OD")]
    m = simulate([inv], [], scenario, action, "od", payment_days={"O1": 60}).metrics
    assert m.financing_interest == pytest.approx(1_000_000 * 0.14 * 45 / 365)
    assert m.outstanding_financing_at_horizon == 1_000_000
    assert m.ending_cash == pytest.approx(2_000_000)


# ---------------------------------------------------------------------------
# Confirmed bugs, now fixed (were strict xfails; kept as regression tests)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("iid_template", ["{n}", "INV/2026/{n:03d}", "INV {n:03d}"])
def test_numeric_invoice_ids_do_not_crash_explanations(iid_template):
    invoices = [_invoice(iid_template.format(n=1000 + k), 300_000, 10 + k) for k in range(4)]
    response = build_evidence_response(invoices, OBLIGATIONS, _scenario(), None, "optimizer")
    assert response["explanations"]["invoices"]
    for explanation in response["explanations"]["invoices"]:
        assert explanation["grounded"], explanation["text"]
        assert explanation["subject"] in explanation["text"]


def test_numeric_buyer_id_with_thin_history_does_not_crash():
    invoices = [_invoice(f"I{k}", 300_000, 10 + k, buyer="42", history=2) for k in range(4)]
    response = build_evidence_response(invoices, OBLIGATIONS, _scenario(), None, "optimizer")
    assert response["explanations"]["invoices"][0]["text"].startswith("Insufficient evidence")
    assert all(e["grounded"] for e in response["explanations"]["invoices"])


def test_invoice_explanation_cost_is_the_invoice_incremental_cost():
    response = build_evidence_response(*load_case_from_csv_texts(*_examples())[:3], None, "optimizer")
    for cf, explanation in zip(response["invoice_counterfactuals"], response["explanations"]["invoices"]):
        outcomes = {(o["action"], o["financing_source"]): o for o in cf["outcomes"]}
        chosen = next(o for o in cf["outcomes"] if o["action"] == cf["recommended_action"]
                      and (cf["recommended_action"] != "FINANCE_OTHER" or o["financing_source"] == cf["recommended_source"]))
        wait = outcomes[("WAIT", None)]
        incremental = (chosen["financing_cost"] + chosen["follow_up_cost"]) - (wait["financing_cost"] + wait["follow_up_cost"])
        assert explanation["facts"]["cost"] == pytest.approx(incremental)


@pytest.mark.parametrize("invented", ["Cost about ₹99k.", "Cost about INR99999.", "Cost is 1e5.", "You save ₹20 crore."])
def test_llm_with_disguised_invented_number_is_rejected(invented):
    facts = {"invoice_id": "I0", "planned_day": 20, "due_day": 10, "cost": 3624.66, "min_history": 5}
    base = Explanation(subject="I0", text="TReDS selected for I0 at a cost of ₹3,625.", facts=facts)
    assert explain_with_llm(base, lambda prompt: invented).llm_rejected


def test_registered_optimizer_matches_gate_calibrated_config():
    text = (ROOT / "docs" / "implementation-gate-result.md").read_text(encoding="utf-8")
    match = re.search(r"Calibrated optimizer: q = ([\d.]+), penalty rate = ([\d.]+)/yr", text)
    assert match
    config = POLICIES["optimizer"].config  # type: ignore[attr-defined]
    assert config.risk_quantile == float(match.group(1))
    assert config.shortfall_penalty_annual_rate == float(match.group(2))


@pytest.mark.parametrize("field", ["opening_cash", "invoice_amount", "obligation_amount"])
def test_non_finite_amounts_are_rejected(field):
    receivables, obligations, financing, settings = _examples()
    if field == "opening_cash":
        settings = settings.replace("opening_cash,1500000", "opening_cash,nan")
    elif field == "invoice_amount":
        receivables = receivables.replace('2026-10-20,"9,00,000"', "2026-10-20,inf")
    else:
        obligations += "2026-10-05,Other,inf\n"
    with pytest.raises(IngestionError):
        load_case_from_csv_texts(receivables, obligations, financing, settings)


def test_infeasible_counterfactual_rows_have_no_fake_numbers():
    invoices = [_invoice("NE", 300_000, 10, eligible=False), _invoice("OK", 300_000, 12)]
    response = build_evidence_response(invoices, OBLIGATIONS, _scenario(), None, "wait")
    rows = [o for cf in response["invoice_counterfactuals"] for o in cf["outcomes"] if not o["feasible"]]
    assert rows
    for row in rows:
        assert row["minimum_cash"] is None and row["delta_total_cost"] is None


def test_analyze_benchmark_handles_zero_failure_cases(tmp_path, monkeypatch):
    module = importlib.import_module("experiments.analyze_benchmark")
    monkeypatch.setattr(module, "ROOT", tmp_path)  # keep any output out of the repo
    failures = tmp_path / "failure-cases.json"
    failures.write_text("[]", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["analyze_benchmark.py", str(failures), "--scenario-count", "1"])
    module.main()


def test_source_fingerprint_is_line_ending_invariant(tmp_path, monkeypatch):
    module = importlib.import_module("experiments.run_implementation_gate")
    fingerprints = []
    for eol in (b"\n", b"\r\n"):
        root = tmp_path / ("lf" if eol == b"\n" else "crlf")
        (root / "src").mkdir(parents=True)
        (root / "experiments").mkdir()
        (root / "src" / "a.py").write_bytes(b"x = 1" + eol + b"y = 2" + eol)
        monkeypatch.setattr(module, "ROOT", root)
        fingerprints.append(module.source_fingerprint())
    assert fingerprints[0] == fingerprints[1]
