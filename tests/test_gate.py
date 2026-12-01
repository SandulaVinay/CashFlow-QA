"""Implementation gate tests (WP4). Quick configurations only."""

import pytest

from decision_lab.data import generate_gate_portfolio
from decision_lab.gate import (
    GATE_COMPARATORS,
    evaluate_gate_criteria,
    quick_gate_config,
    render_gate_markdown,
    run_gate,
)


def uniform(dsf, dc, n=24):
    return {k: [(dsf, dc)] * n for k in GATE_COMPARATORS}


def totals(opt, comp):
    return {k: (opt, comp) for k in GATE_COMPARATORS}


def decide(diffs, cost_totals, wait_rate=0.9):
    return evaluate_gate_criteria(diffs, cost_totals, wait_rate, resamples=300, seed=1)


def test_go_when_every_criterion_holds():
    result = decide(uniform(-2.0, -100.0), totals(900.0, 1000.0))
    assert result.decision == "GO"
    assert all(c.passed for c in result.comparators.values())
    assert result.failures == []


def test_go_through_cost_option_b():
    result = decide(uniform(0.0, -50.0), totals(800.0, 1000.0))
    assert result.decision == "GO"
    c = result.comparators["largest_first"]
    assert not c.g2a and c.g2b and c.cost_change == pytest.approx(-0.2)


def test_no_go_when_g1_fails():
    result = decide(uniform(1.0, -100.0), totals(500.0, 1000.0))
    assert result.decision == "NO-GO"
    assert not result.comparators["largest_first"].g1
    assert any(f.startswith("G1 failed") for f in result.failures)


def test_no_go_when_g2_fails():
    result = decide(uniform(0.0, 0.0), totals(1000.0, 1000.0))
    assert result.decision == "NO-GO"
    c = result.comparators["cash_threshold"]
    assert c.g1 and not c.g2 and c.g3


def test_no_go_when_g3_fails():
    pairs = [(-3.5, -10.0)] * 17 + [(0.6, 10.0)] * 7
    diffs = {k: pairs for k in GATE_COMPARATORS}
    result = decide(diffs, totals(900.0, 1000.0))
    c = result.comparators["earliest_due_first"]
    assert c.g1 and c.g2a and not c.g3
    assert c.g3_share == pytest.approx(17 / 24)
    assert result.decision == "NO-GO"


def test_no_go_when_only_one_comparator_fails():
    diffs = uniform(-2.0, -100.0)
    diffs["follow_up_plus_largest_first"] = [(0.0, 0.0)] * 24
    result = decide(diffs, totals(900.0, 1000.0))
    assert result.decision == "NO-GO"
    assert not result.comparators["follow_up_plus_largest_first"].passed
    assert result.comparators["largest_first"].passed


def test_invalid_when_v0_fails():
    result = decide(uniform(-2.0, -100.0), totals(900.0, 1000.0), wait_rate=0.4)
    assert result.decision == "INVALID"
    assert not result.v0_pass
    assert result.failures[0].startswith("V0 failed")


def test_option_b_unavailable_when_comparator_cost_zero():
    result = decide(uniform(0.0, -1.0), totals(0.0, 0.0))
    c = result.comparators["largest_first"]
    assert not c.g2b_available and not c.g2b and c.cost_change is None
    assert result.decision == "NO-GO"


def _stable_view(result):
    data = result.model_dump(mode="json")
    return {
        "decision": data["decision"],
        "ablation": data["ablation"],
        "policy_summaries": data["policy_summaries"],
        "calibration": data["calibration"],
        "sensitivity": data["sensitivity"],
        "per_portfolio": data["per_portfolio"],
    }


def test_run_gate_quick_is_reproducible_and_renders():
    first = run_gate(quick_gate_config())
    second = run_gate(quick_gate_config())
    assert _stable_view(first) == _stable_view(second)
    assert first.decision.decision in {"GO", "NO-GO", "INVALID"}
    assert set(first.policy_summaries) >= {"wait", "optimizer", "optimizer_finance_only", *GATE_COMPARATORS}

    markdown = render_gate_markdown(first)
    assert "Decision:" in markdown
    for name in GATE_COMPARATORS:
        assert name in markdown
    assert "optimizer_finance_only" in markdown
    assert "₹" not in markdown  # ASCII-safe amounts ("INR")


def test_generate_gate_portfolio_contract():
    a = generate_gate_portfolio(99, 150)
    b = generate_gate_portfolio(99, 150)
    assert [i.model_dump() for i in a[0]] == [i.model_dump() for i in b[0]]
    assert [o.model_dump() for o in a[1]] == [o.model_dump() for o in b[1]]
    assert a[2].model_dump() == b[2].model_dump()

    invoices, obligations, s = a
    assert len(invoices) == 150
    assert s.horizon_days == 91
    treds = next(o for o in s.financing_offers if o.source == "TReDS")
    od = next(o for o in s.financing_offers if o.source == "OD")
    assert treds.advance_rate == 1.0 and treds.facility_limit is None
    receivables = sum(i.amount for i in invoices)
    assert od.facility_limit is not None
    assert 0.15 * receivables - 1 <= od.facility_limit <= 0.35 * receivables + 1
    assert all(o.fee_rate == 0 for o in s.financing_offers)
    assert all(i.invoice_date <= s.as_of_date for i in invoices)
    assert all(25_000 <= i.amount <= 5_000_000 for i in invoices)
    load = sum(o.amount for o in obligations)
    assert 0.85 * receivables - 10 <= load <= 1.15 * receivables + 10
    assert s.follow_up_cost_per_invoice == 1_000
    assert len({i.buyer_id for i in invoices}) <= max(8, 150 // 12)
    other = generate_gate_portfolio(100, 150)[0]
    assert [i.amount for i in other] != [i.amount for i in invoices]


def test_cli_refuses_decision_doc_without_protocol(tmp_path, monkeypatch, capsys):
    import experiments.run_implementation_gate as cli

    monkeypatch.setattr(cli, "PROTOCOL_PATH", tmp_path / "missing-protocol.md")
    monkeypatch.setattr(cli, "RESULT_PATH", tmp_path / "result.md")
    code = cli.main(["--portfolio-sizes", "30", "--write-decision-doc", "--out-dir", str(tmp_path)])
    assert code == 2
    assert "does not exist" in capsys.readouterr().out
    assert not (tmp_path / "result.md").exists()

    with pytest.raises(SystemExit):
        cli.parse_args(["--quick", "--write-decision-doc"])


def test_cli_quick_writes_outputs(tmp_path):
    import experiments.run_implementation_gate as cli

    assert cli.main(["--quick", "--out-dir", str(tmp_path)]) == 0
    (run_dir,) = list(tmp_path.iterdir())
    assert {p.name for p in run_dir.iterdir()} == {"summary.json", "report.md", "pairs.csv"}
