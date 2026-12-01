"""Implementation gate protocol v2 (cost-bounded) tests. Quick configurations only."""

from __future__ import annotations

import pytest

from decision_lab.data import generate_gate_portfolio
from decision_lab.gate import (
    GATE_COMPARATORS,
    GATE_V2_COMPARATORS,
    GATE_V2_OVERFINANCING_COMPARATORS,
    SHORTFALL_PRICE_PRIMARY,
    SHORTFALL_PRICES_ROBUSTNESS,
    GateConfig,
    GateDecision,
    GateDecisionV2,
    economic_cost,
    evaluate_gate_criteria_v2,
    gate_config_v2,
    gate_policies,
    guard_comparators,
    quick_gate_config_v2,
    render_gate_markdown,
    run_gate,
    select_calibration_row_v2,
)
from decision_lab.policies import (
    OVERFINANCING_POLICIES,
    POLICIES,
    finance_all_feasible,
    largest_first,
    treds_all_feasible,
)
from decision_lab.simulator import simulate, treds_feasible

PRICES = (SHORTFALL_PRICE_PRIMARY, *SHORTFALL_PRICES_ROBUSTNESS)


# --- v1 stays v1 ------------------------------------------------------------


def test_v1_official_config_is_unchanged():
    c = GateConfig()
    assert c.seed == 20261201 and c.calibration_seed == 20261101
    assert c.penalty_rate_grid == (1.0, 4.0, 16.0)
    assert c.protocol_version == "v1"
    assert c.comparators == GATE_COMPARATORS
    assert c.follow_up_success_range == (0.3, 0.7)
    assert gate_policies(c) == ("wait", "follow_up_all", *GATE_COMPARATORS, "optimizer", "optimizer_finance_only")


def test_overfinancing_policies_are_not_recommendation_policies():
    assert set(OVERFINANCING_POLICIES).isdisjoint(POLICIES)


def test_v2_config_matches_protocol():
    c = gate_config_v2()
    assert c.protocol_version == "v2"
    assert (c.seed, c.calibration_seed) == (20261215, 20261115)
    assert c.penalty_rate_grid == (0.36, 1.0, 4.0, 16.0)
    assert c.follow_up_success_range == (0.4, 0.95)
    assert c.comparators == (*GATE_COMPARATORS, "finance_all_feasible", "treds_all_feasible")
    assert guard_comparators(c) == GATE_COMPARATORS
    # Everything else identical to v1.
    v1 = GateConfig()
    for field in (
        "portfolio_sizes",
        "portfolios_per_size",
        "realizations",
        "sensitivity_realizations",
        "sensitivity_shocks",
        "calibration_realizations",
        "risk_quantile_grid",
        "buyer_shock_probability",
        "buyer_shock_days",
        "bootstrap_resamples",
    ):
        assert getattr(c, field) == getattr(v1, field), field
    assert (SHORTFALL_PRICE_PRIMARY, SHORTFALL_PRICES_ROBUSTNESS) == (0.36, (0.24, 0.60))


def test_generator_range_changes_only_follow_up_probability():
    inv1, obl1, sc1 = generate_gate_portfolio(5, 60)
    inv1b, _, sc1b = generate_gate_portfolio(5, 60, (0.3, 0.7))
    inv2, obl2, sc2 = generate_gate_portfolio(5, 60, (0.4, 0.95))
    assert inv1 == inv1b and sc1 == sc1b  # default is the v1 range
    assert inv1 == inv2 and obl1 == obl2
    assert sc1.model_dump(exclude={"follow_up_success_probability"}) == sc2.model_dump(
        exclude={"follow_up_success_probability"}
    )
    assert 0.3 <= sc1.follow_up_success_probability <= 0.7
    assert 0.4 <= sc2.follow_up_success_probability <= 0.95


def test_generator_rejects_bad_range():
    with pytest.raises(ValueError):
        generate_gate_portfolio(1, 10, (0.9, 0.4))


# --- over-financing comparators --------------------------------------------


@pytest.mark.parametrize("seed", [3, 11, 29])
def test_finance_all_feasible_finances_everything_the_facilities_allow(seed):
    invoices, obligations, scenario = generate_gate_portfolio(seed, 80)
    actions = finance_all_feasible(invoices, obligations, scenario)
    result = simulate(invoices, obligations, scenario, actions, "finance_all_feasible", include_cash_curve=False)
    by_id = {a.invoice_id: a for a in actions}
    # Every TReDS-feasible invoice is on TReDS (no TReDS facility limit in gate portfolios).
    for invoice in invoices:
        if treds_feasible(invoice, scenario):
            assert by_id[invoice.invoice_id].action == "FINANCE_TREDS"
    assert result.metrics.financed_invoice_count >= sum(
        1 for a in largest_first(invoices, obligations, scenario) if a.action.startswith("FINANCE")
    )
    assert all(a.action != "FOLLOW_UP" for a in actions)


@pytest.mark.parametrize("seed", [3, 11])
def test_treds_all_feasible_is_exactly_the_feasible_set(seed):
    invoices, obligations, scenario = generate_gate_portfolio(seed, 80)
    actions = treds_all_feasible(invoices, obligations, scenario)
    financed = {a.invoice_id for a in actions if a.action == "FINANCE_TREDS"}
    assert financed == {i.invoice_id for i in invoices if treds_feasible(i, scenario)}
    assert {a.action for a in actions} <= {"FINANCE_TREDS", "WAIT"}
    simulate(invoices, obligations, scenario, actions, "treds_all_feasible", include_cash_curve=False)


def test_overfinancing_policies_are_deterministic_and_order_invariant():
    invoices, obligations, scenario = generate_gate_portfolio(7, 50)
    for fn in (finance_all_feasible, treds_all_feasible):
        a = fn(invoices, obligations, scenario)
        b = fn(list(reversed(invoices)), obligations, scenario)
        assert {x.invoice_id: x for x in a} == {x.invoice_id: x for x in b}


# --- J and the decision rule -----------------------------------------------


def test_economic_cost_formula():
    assert economic_cost(1_000.0, 365_000.0, 0.36) == pytest.approx(1_000.0 + 360.0)
    assert economic_cost(0.0, 0.0, 0.6) == 0.0


def rows(dsf=-1.0, dj=-500.0, n=24, **overrides):
    row = {"dSF": dsf, **{f"dJ@{p}": dj for p in PRICES}}
    row.update(overrides)
    return [dict(row) for _ in range(n)]


def all_comparators(**kwargs):
    return {k: rows(**kwargs) for k in GATE_V2_COMPARATORS}


def decide_v2(diffs, wait_rate=0.9):
    return evaluate_gate_criteria_v2(diffs, GATE_COMPARATORS, wait_rate, resamples=300, seed=1)


def test_v2_go_when_every_criterion_holds():
    d = decide_v2(all_comparators())
    assert d.decision == "GO"
    assert all(c.passed for c in d.comparators.values())
    assert {c.role for c in d.comparators.values()} == {"guard", "over-financing"}


def test_v2_invalid_when_wait_rarely_short():
    assert decide_v2(all_comparators(), wait_rate=0.3).decision == "INVALID"


def test_e1_needs_ci_upper_below_zero():
    diffs = all_comparators()
    diffs["largest_first"] = rows(dj=-5_000.0, n=12) + rows(dj=4_000.0, n=12)  # mean < 0, CI crosses 0
    d = decide_v2(diffs)
    c = d.comparators["largest_first"]
    assert c.mean_dj_primary < 0 and c.ci_dj_primary[1] >= 0
    assert not c.e1 and d.decision == "NO-GO"


def test_e2_fails_when_a_robustness_price_reverses_the_sign():
    diffs = all_comparators()
    diffs["cash_threshold"] = rows(**{f"dJ@{SHORTFALL_PRICES_ROBUSTNESS[0]}": 50.0})
    d = decide_v2(diffs)
    assert not d.comparators["cash_threshold"].e2
    assert d.comparators["cash_threshold"].e1
    assert d.decision == "NO-GO"


def test_e3_needs_75_percent_of_portfolios():
    diffs = all_comparators()
    diffs["earliest_due_first"] = rows(dj=-2_000.0, n=17) + rows(dj=100.0, n=7)  # 71% <= 0
    d = decide_v2(diffs)
    c = d.comparators["earliest_due_first"]
    assert c.e1 and not c.e3 and d.decision == "NO-GO"


def test_l1_applies_to_guard_comparators_only():
    diffs = all_comparators()
    for name in GATE_V2_OVERFINANCING_COMPARATORS:
        diffs[name] = rows(dsf=+15.0)  # far more shortfall days than finance-everything: allowed
    d = decide_v2(diffs)
    assert d.decision == "GO"
    for name in GATE_V2_OVERFINANCING_COMPARATORS:
        assert not d.comparators[name].l1_applies and d.comparators[name].l1

    diffs["largest_first"] = rows(dsf=+2.0)  # worse than a guard comparator: not allowed
    d = decide_v2(diffs)
    assert not d.comparators["largest_first"].l1 and d.decision == "NO-GO"


# --- calibration -------------------------------------------------------------


def cal_row(q, rate, j, qualifies):
    return {
        "risk_quantile": q,
        "shortfall_penalty_annual_rate": rate,
        "mean_j_primary": j,
        "mean_shortfall_days": 0.0,
        "mean_total_action_cost": 0.0,
        "qualifies": qualifies,
    }


def test_v2_calibration_picks_lowest_j_among_qualifying_with_tie_breaks():
    chosen, rule = select_calibration_row_v2(
        [
            cal_row(0.5, 1.0, 100.0, False),  # cheapest but not non-inferior
            cal_row(0.9, 4.0, 200.0, True),
            cal_row(0.75, 16.0, 200.0, True),
            cal_row(0.75, 0.36, 200.0, True),
        ]
    )
    assert (chosen["risk_quantile"], chosen["shortfall_penalty_annual_rate"]) == (0.75, 0.36)
    assert "non-inferior" in rule


def test_v2_calibration_falls_back_to_lowest_j():
    chosen, rule = select_calibration_row_v2([cal_row(0.5, 1.0, 300.0, False), cal_row(0.9, 4.0, 250.0, False)])
    assert chosen["mean_j_primary"] == 250.0
    assert rule.startswith("no config non-inferior")


# --- end to end (quick) ------------------------------------------------------


def test_quick_v2_run_is_reproducible_and_renders():
    first = run_gate(quick_gate_config_v2())
    second = run_gate(quick_gate_config_v2())
    assert isinstance(first.decision, GateDecisionV2)
    assert isinstance(first.v1_style_reference, GateDecision)
    assert set(first.decision.comparators) == set(GATE_V2_COMPARATORS)
    assert first.decision.model_dump() == second.decision.model_dump()
    assert first.policy_summaries == second.policy_summaries
    assert "mean_j_primary" in first.calibration["grid"][0]
    markdown = render_gate_markdown(first)
    assert markdown.startswith("# Implementation Gate Result: Protocol v2")
    for name in GATE_V2_COMPARATORS:
        assert name in markdown
    assert "v1-style reference" in markdown
    assert "Follow-up exercise" in markdown
    markdown.encode("ascii")  # Windows-console safe


def test_v1_quick_run_has_no_v2_artifacts():
    from decision_lab.gate import quick_gate_config

    result = run_gate(quick_gate_config())
    assert isinstance(result.decision, GateDecision)
    assert result.v1_style_reference is None
    assert "mean_j_primary" not in result.calibration["grid"][0]
    assert render_gate_markdown(result).startswith("# Implementation Gate Result\n")


# --- CLI ----------------------------------------------------------------------


def test_cli_v2_rejects_configuration_flags_and_force():
    import experiments.run_implementation_gate as cli

    with pytest.raises(SystemExit):
        cli.parse_args(["--protocol", "v2", "--seed", "1"])
    with pytest.raises(SystemExit):
        cli.parse_args(["--protocol", "v2", "--write-decision-doc", "--force"])
    args = cli.parse_args(["--protocol", "v2"])
    assert cli.build_config(args) == gate_config_v2()
    assert cli.build_config(cli.parse_args(["--protocol", "v2", "--quick"])) == quick_gate_config_v2()
    assert cli.build_config(cli.parse_args([])) == GateConfig()
    assert cli.result_path_for("v2").name == "implementation-gate-result-v2.md"
    assert cli.protocol_path_for("v2").name == "implementation-gate-protocol-v2.md"
    assert cli.result_path_for("v1") == cli.RESULT_PATH


def test_cli_v1_paths_follow_monkeypatched_module_paths(tmp_path, monkeypatch):
    import experiments.run_implementation_gate as cli

    monkeypatch.setattr(cli, "RESULT_PATH", tmp_path / "r.md")
    monkeypatch.setattr(cli, "PROTOCOL_PATH", tmp_path / "p.md")
    assert cli.result_path_for("v1") == tmp_path / "r.md"
    assert cli.protocol_path_for("v1") == tmp_path / "p.md"
