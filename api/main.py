from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from decision_lab.data import generate_demo
from decision_lab.engine import compare_policies
from decision_lab.ingest import IngestionError, load_case_from_csv_texts
from decision_lab.models import Invoice, Obligation, Scenario
from decision_lab.report import build_evidence_response, validate_policy_names


app = FastAPI(
    title="MSME Receivables Decision Lab",
    version="0.2.0",
    description="Research prototype for comparing MSME receivables actions under cash-flow constraints.",
)


class CompareRequest(BaseModel):
    invoices: list[Invoice]
    obligations: list[Obligation]
    scenario: Scenario
    policies: list[str] = Field(default_factory=list)


class EvidenceRequest(CompareRequest):
    base_policy: str = "optimizer"
    max_counterfactual_invoices: int = Field(10, ge=0, le=200)


class CsvCompareRequest(BaseModel):
    receivables_csv: str
    obligations_csv: str
    financing_csv: str
    settings_csv: str
    policies: list[str] = Field(default_factory=list)
    base_policy: str = "optimizer"
    max_counterfactual_invoices: int = Field(10, ge=0, le=200)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "msme-receivables-decision-lab"}


@app.get("/generate-demo")
def generate_demo_endpoint() -> dict:
    invoices, obligations, scenario = generate_demo(seed=42)
    return {
        "invoices": [item.model_dump(mode="json") for item in invoices],
        "obligations": [item.model_dump(mode="json") for item in obligations],
        "scenario": scenario.model_dump(mode="json"),
    }


@app.post("/compare")
def compare(request: CompareRequest) -> dict:
    try:
        results = compare_policies(
            request.invoices,
            request.obligations,
            request.scenario,
            request.policies or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "results": [result.model_dump(mode="json") for result in results]
    }


def _evidence(invoices, obligations, scenario, policies, base_policy, max_invoices) -> dict:
    try:
        validate_policy_names(policies or None, base_policy)
        return build_evidence_response(
            invoices, obligations, scenario, policies or None, base_policy, max_invoices
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/evidence")
def evidence(request: EvidenceRequest) -> dict:
    """Policy comparison plus evidence table, counterfactuals and grounded explanations."""
    return _evidence(
        request.invoices,
        request.obligations,
        request.scenario,
        request.policies,
        request.base_policy,
        request.max_counterfactual_invoices,
    )


@app.post("/compare-csv")
def compare_csv(request: CsvCompareRequest) -> dict:
    """Same as /evidence, from CSV text (receivables with history, obligations, financing, settings)."""
    try:
        invoices, obligations, scenario, warnings = load_case_from_csv_texts(
            request.receivables_csv,
            request.obligations_csv,
            request.financing_csv,
            request.settings_csv,
        )
    except IngestionError as exc:
        raise HTTPException(status_code=400, detail=exc.errors) from exc
    response = _evidence(
        invoices,
        obligations,
        scenario,
        request.policies,
        request.base_policy,
        request.max_counterfactual_invoices,
    )
    response["ingestion_warnings"] = warnings
    return response
