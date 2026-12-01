"""API route tests. Route functions are called directly (httpx/TestClient is not installed)."""

from pathlib import Path

import pytest
from fastapi import HTTPException

from api.main import (
    CompareRequest,
    CsvCompareRequest,
    EvidenceRequest,
    app,
    compare,
    compare_csv,
    evidence,
    generate_demo_endpoint,
    health,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def csv_request(**overrides) -> CsvCompareRequest:
    data = {
        f"{name}_csv": (EXAMPLES / f"{name}.csv").read_text(encoding="utf-8-sig")
        for name in ("receivables", "obligations", "financing", "settings")
    }
    data.update(overrides)
    return CsvCompareRequest(**data)


def test_routes_registered_and_version():
    paths = {route.path for route in app.routes}
    assert {"/health", "/generate-demo", "/compare", "/evidence", "/compare-csv"} <= paths
    assert app.version == "0.2.0"
    assert health()["status"] == "ok"


def test_compare_csv_with_examples_returns_expected_keys():
    response = compare_csv(csv_request(max_counterfactual_invoices=3))
    assert {
        "results", "planning_view", "action_evidence_table", "invoice_counterfactuals",
        "explanations", "optimizer_trace", "disclaimer", "ingestion_warnings", "recommended_actions",
    } <= set(response)
    assert response["planning_view"].startswith("optimizer_quantile_q=")
    assert len(response["action_evidence_table"]) == 4
    assert len(response["invoice_counterfactuals"]) == 3
    assert len(response["explanations"]["invoices"]) == 3
    assert response["ingestion_warnings"]


def test_compare_csv_with_baseline_uses_expected_view():
    response = compare_csv(csv_request(base_policy="largest_first", policies=["wait", "largest_first"]))
    assert response["planning_view"] == "expected"
    assert response["optimizer_trace"] is None
    assert [r["policy"] for r in response["results"]] == ["wait", "largest_first"]


def test_bad_csv_raises_400():
    bad = "invoice_id,buyer_id,invoice_date,due_date,amount\nX,B,2026-09-01,31/12/2026,100\n"
    with pytest.raises(HTTPException) as info:
        compare_csv(csv_request(receivables_csv=bad))
    assert info.value.status_code == 400
    assert any("not ISO YYYY-MM-DD" in e for e in info.value.detail)


def test_unknown_policy_raises_400():
    with pytest.raises(HTTPException) as info:
        compare_csv(csv_request(policies=["nope"]))
    assert info.value.status_code == 400
    with pytest.raises(HTTPException) as info:
        compare_csv(csv_request(base_policy="nope"))
    assert info.value.status_code == 400


def test_evidence_and_compare_on_demo():
    demo = generate_demo_endpoint()
    request = EvidenceRequest(**demo, max_counterfactual_invoices=2)
    response = evidence(request)
    assert len(response["invoice_counterfactuals"]) == 2
    assert response["explanations"]["comparison"]["text"]
    results = compare(CompareRequest(**demo, policies=["wait", "optimizer"]))["results"]
    assert [r["policy"] for r in results] == ["wait", "optimizer"]
    with pytest.raises(HTTPException):
        compare(CompareRequest(**demo, policies=["nope"]))


def test_decision_lab_cli_runs_on_examples(tmp_path, capsys):
    import experiments.run_decision_lab as cli

    assert cli.main(["--realizations", "2", "--max-counterfactual-invoices", "2", "--out-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "\u20b9" not in out and "INR" in out
    (run_dir,) = list(tmp_path.iterdir())
    assert {p.name for p in run_dir.iterdir()} == {"response.json", "report.md"}
    assert cli.main(["--policies", "nope", "--out-dir", str(tmp_path)]) == 2
