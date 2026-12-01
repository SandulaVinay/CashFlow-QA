"""Tests for the code-review fixes (round 3)."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from api.main import CompareRequest
from decision_lab.data import generate_demo
from decision_lab.gate import (
    GATE_COMPARATORS,
    evaluate_gate_criteria,
    gate_cost_caveat,
    quick_gate_config,
    render_gate_markdown,
    run_gate,
    select_calibration_row,
)
from decision_lab.models import FinancingOffer, Invoice, Obligation, Scenario


# --- API / model input validation -------------------------------------------


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_input_models_reject_non_finite_numbers(bad):
    invoices, obligations, scenario = generate_demo(seed=42)
    data = scenario.model_dump()
    data["opening_cash"] = bad
    with pytest.raises(ValidationError):
        Scenario(**data)
    with pytest.raises(ValidationError):
        Invoice(**{**invoices[0].model_dump(), "amount": bad})
    with pytest.raises(ValidationError):
        Obligation(date=date(2026, 10, 1), category="Tax", amount=bad)
    with pytest.raises(ValidationError):
        FinancingOffer(source="OD", annual_rate=0.1, fee_rate=0, advance_rate=0.8, max_amount=bad)
    # A JSON body with NaN (json.loads accepts it) is rejected at validation time
    # (HTTP 422) instead of producing an unserialisable 500 response.
    with pytest.raises(ValidationError):
        CompareRequest(
            invoices=[i.model_dump() for i in invoices],
            obligations=[o.model_dump() for o in obligations],
            scenario=data,
        )


# --- Calibration selection rule ---------------------------------------------


def _row(q, rate, sf, cost, qualifies):
    return {
        "risk_quantile": q,
        "shortfall_penalty_annual_rate": rate,
        "mean_shortfall_days": sf,
        "mean_total_action_cost": cost,
        "qualifies": qualifies,
    }


def test_calibration_picks_cheapest_non_inferior_config_with_tie_breaks():
    rows = [
        _row(0.9, 16, 0.1, 500.0, True),
        _row(0.75, 4, 3.0, 100.0, True),
        _row(0.75, 1, 4.0, 100.0, True),  # same cost: smaller rate wins at the same q
        _row(0.5, 16, 9.0, 50.0, False),  # cheapest overall but not non-inferior
    ]
    chosen, rule = select_calibration_row(rows)
    assert (chosen["risk_quantile"], chosen["shortfall_penalty_annual_rate"]) == (0.75, 1)
    assert rule.startswith("lowest mean total action cost")

    rows.append(_row(0.5, 4, 2.0, 100.0, True))  # same cost, smaller q wins
    chosen, _ = select_calibration_row(rows)
    assert (chosen["risk_quantile"], chosen["shortfall_penalty_annual_rate"]) == (0.5, 4)


def test_calibration_falls_back_to_lowest_shortfall_when_none_qualifies():
    rows = [
        _row(0.5, 1, 9.0, 10.0, False),
        _row(0.9, 16, 2.0, 900.0, False),
        _row(0.75, 16, 2.0, 800.0, False),  # same SF, lower cost wins
    ]
    chosen, rule = select_calibration_row(rows)
    assert (chosen["risk_quantile"], chosen["shortfall_penalty_annual_rate"]) == (0.75, 16)
    assert rule.startswith("no config non-inferior")
    with pytest.raises(ValueError):
        select_calibration_row([])


# --- Gate statistics ----------------------------------------------------------


def test_g2a_needs_bootstrap_ci_upper_below_zero_not_just_the_mean():
    # Mean dSF = (23 * 0.4 - 40) / 24 = -1.28 <= -1, but one outlier portfolio
    # carries it: resamples without it have mean +0.4, so the CI upper bound is > 0.
    pairs = [(0.4, 10.0)] * 23 + [(-40.0, 10.0)]
    diffs = {k: pairs for k in GATE_COMPARATORS}
    totals = {k: (1100.0, 1000.0) for k in GATE_COMPARATORS}
    result = evaluate_gate_criteria(diffs, totals, 0.9, resamples=2000, seed=20261201)
    c = result.comparators["largest_first"]
    assert c.mean_dsf == pytest.approx(-1.2833, abs=1e-3)
    assert c.ci_dsf[1] > 0
    assert c.g1 and not c.g2a and not c.g2b and not c.g2
    assert result.decision == "NO-GO"


def test_bootstrap_is_paired_and_seeded_per_comparator():
    pairs = [(float(i), float(10 * i)) for i in range(24)]
    diffs = {k: pairs for k in GATE_COMPARATORS}
    totals = {k: (1.0, 1.0) for k in GATE_COMPARATORS}
    result = evaluate_gate_criteria(diffs, totals, 0.9, resamples=500, seed=7)
    cis = {(c.ci_dsf, c.ci_dcost) for c in result.comparators.values()}
    assert len(cis) == 1  # fresh Random(seed) per comparator: identical inputs, identical CIs
    ((ci_dsf, ci_dc),) = cis
    # Same resampled indices for both columns, and dC = 10 * dSF in every portfolio.
    assert ci_dc[0] == pytest.approx(10 * ci_dsf[0]) and ci_dc[1] == pytest.approx(10 * ci_dsf[1])


def test_cost_caveat_names_costlier_comparators():
    diffs = {k: [(-2.0, 100.0)] * 24 for k in GATE_COMPARATORS}
    diffs["follow_up_plus_largest_first"] = [(-2.0, -100.0)] * 24
    totals = {k: (1500.0, 1000.0) for k in GATE_COMPARATORS}
    totals["earliest_due_first"] = (1500.0, 500.0)
    totals["follow_up_plus_largest_first"] = (1500.0, 3000.0)
    decision = evaluate_gate_criteria(diffs, totals, 0.9, resamples=200, seed=1)
    assert decision.decision == "GO"
    caveat = gate_cost_caveat(decision)
    assert caveat is not None
    assert "higher than 4 of 5 comparators (+50.0% to +200.0%)" in caveat
    assert "`follow_up_plus_largest_first`" not in caveat

    cheaper = evaluate_gate_criteria(
        {k: [(-2.0, -100.0)] * 24 for k in GATE_COMPARATORS},
        {k: (800.0, 1000.0) for k in GATE_COMPARATORS},
        0.9,
        resamples=200,
        seed=1,
    )
    assert gate_cost_caveat(cheaper) is None


def test_rendered_go_carries_the_cost_caveat():
    result = run_gate(quick_gate_config())
    caveat = gate_cost_caveat(result.decision)
    markdown = render_gate_markdown(result)
    if result.decision.decision == "GO" and caveat:
        assert caveat in markdown
    else:
        assert "Cost caveat" not in markdown


# --- Decision doc audit trail -------------------------------------------------


def test_compose_decision_doc_keeps_run_history_and_notes():
    import experiments.run_implementation_gate as cli

    previous = (
        "# Implementation Gate Result\r\n\r\nDecision: **GO**\r\n\r\n## Run history\r\n\r\n"
        "- run-1 -> GO\r\n- run-2 -> GO\r\n\r\n## Analyst notes\r\n\r\n- hand-written note\r\n"
    )
    doc = cli.compose_decision_doc("# Implementation Gate Result\n\nDecision: **NO-GO**\n", "- run-3 -> NO-GO", previous)
    assert "\r" not in doc
    assert doc.count("## Run history") == 1
    assert doc.index("- run-1") < doc.index("- run-2") < doc.index("- run-3") < doc.index("## Analyst notes")
    assert doc.rstrip().endswith("- hand-written note")
    assert "Decision: **NO-GO**" in doc and "Decision: **GO**" not in doc

    fresh = cli.compose_decision_doc("# R\n", "- run-1 -> GO", None)
    assert fresh == "# R\n\n## Run history\n\n- run-1 -> GO\n"


def test_second_decision_doc_write_appends_history(tmp_path, monkeypatch):
    import experiments.run_implementation_gate as cli

    protocol = tmp_path / "protocol.md"
    protocol.write_text("protocol v1\n", encoding="utf-8")
    result_path = tmp_path / "result.md"
    monkeypatch.setattr(cli, "PROTOCOL_PATH", protocol)
    monkeypatch.setattr(cli, "RESULT_PATH", result_path)
    small = [
        "--portfolio-sizes", "30", "--portfolios-per-size", "1", "--realizations", "2",
        "--sensitivity-realizations", "1", "--sensitivity-shocks", "7", "--calibration-realizations", "2",
        "--risk-quantile-grid", "0.75", "--penalty-rate-grid", "1", "--bootstrap-resamples", "50",
        "--out-dir", str(tmp_path / "out"), "--write-decision-doc", "--force",
    ]
    assert cli.main(small) == 0
    result_path.write_text(
        result_path.read_text(encoding="utf-8") + "\n## Analyst notes\n\n- keep me\n", encoding="utf-8"
    )
    assert cli.main(small) == 0
    text = result_path.read_text(encoding="utf-8")
    history = text.split("## Run history", 1)[1]
    assert history.count("python experiments/run_implementation_gate.py") == 2
    assert "source SHA-256" in history
    assert text.rstrip().endswith("- keep me")
