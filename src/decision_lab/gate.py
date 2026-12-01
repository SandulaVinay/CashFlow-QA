"""Implementation gate (WP4): calibrated, paired, pre-registered GO/NO-GO test.

See ``docs/implementation-gate-protocol.md`` for the protocol this module
implements. ``evaluate_gate_criteria`` is a pure function of the per-portfolio
differences so the decision rule can be unit-tested on synthetic arrays.
"""

from __future__ import annotations

import random
import statistics
import time
from dataclasses import asdict, dataclass, replace
from typing import Callable, Literal

from pydantic import BaseModel, Field

from .data import generate_gate_portfolio
from .evaluation import (
    decision_stability,
    evaluate_on_realization,
    realization_seed,
    sample_realization,
)
from .policies import POLICIES, OptimizerConfig, make_optimizer

GATE_COMPARATORS = (
    "largest_first",
    "earliest_due_first",
    "highest_delay_risk_first",
    "cash_threshold",
    "follow_up_plus_largest_first",
)
GATE_POLICIES = ("wait", "follow_up_all", *GATE_COMPARATORS, "optimizer", "optimizer_finance_only")

POLICY_VERSION = "decision-lab-v3"
MODEL_VERSION = "payment-timing-v2+financing-terms-v2"

# Pre-registered thresholds (see the protocol doc).
V0_MIN_WAIT_SHORTFALL_RATE = 0.50
G1_MAX_MEAN_DSF = 0.5
G1_MAX_CI_UPPER_DSF = 1.0
G2A_MAX_MEAN_DSF = -1.0
G2B_MAX_COST_CHANGE = -0.10
G3_MIN_SHARE = 0.75
CALIBRATION_SF_TOLERANCE = 0.25


@dataclass(frozen=True)
class GateConfig:
    portfolio_sizes: tuple[int, ...] = (100, 250, 500, 1000)
    portfolios_per_size: int = 6  # 24 portfolios
    realizations: int = 100
    sensitivity_realizations: int = 30
    # shock 0 = first sensitivity_realizations of the main run without buyer shocks
    sensitivity_shocks: tuple[int, ...] = (7, 15, 30)
    seed: int = 20261201
    calibration_seed: int = 20261101
    calibration_realizations: int = 50
    risk_quantile_grid: tuple[float, ...] = (0.5, 0.75, 0.9)
    penalty_rate_grid: tuple[float, ...] = (1.0, 4.0, 16.0)
    buyer_shock_probability: float = 0.10
    buyer_shock_days: tuple[int, int] = (7, 30)
    bootstrap_resamples: int = 5_000

    def to_dict(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()}


def quick_gate_config() -> GateConfig:
    """Tiny configuration for tests and smoke runs (never a decision)."""
    return GateConfig(
        portfolio_sizes=(30,),
        portfolios_per_size=2,
        realizations=5,
        sensitivity_realizations=5,
        sensitivity_shocks=(15,),
        risk_quantile_grid=(0.75,),
        penalty_rate_grid=(4.0,),
        calibration_realizations=5,
        bootstrap_resamples=200,
    )


# ---------------------------------------------------------------------------
# Decision rule (pure)
# ---------------------------------------------------------------------------


class ComparatorCriteria(BaseModel):
    comparator: str
    portfolio_count: int
    mean_dsf: float
    ci_dsf: tuple[float, float]
    mean_dcost: float
    ci_dcost: tuple[float, float]
    optimizer_cost_total: float
    comparator_cost_total: float
    cost_change: float | None  # sum(Cost_opt)/sum(Cost_K) - 1; None when sum(Cost_K) == 0
    g1: bool
    g2a: bool
    g2b_available: bool
    g2b: bool
    g2: bool
    g3_share: float
    g3: bool
    passed: bool
    failures: list[str] = Field(default_factory=list)


class GateDecision(BaseModel):
    decision: Literal["GO", "NO-GO", "INVALID"]
    v0_wait_shortfall_rate: float
    v0_pass: bool
    comparators: dict[str, ComparatorCriteria]
    failures: list[str]


def _quantile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    position = (len(sorted_values) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1 - weight) + sorted_values[upper] * weight


def _bootstrap_ci(
    pairs: list[tuple[float, float]], resamples: int, seed: int
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Paired percentile bootstrap (95%) of the means of both columns."""
    n = len(pairs)
    rng = random.Random(seed)
    mean_a: list[float] = []
    mean_b: list[float] = []
    for _ in range(resamples):
        sa = 0.0
        sb = 0.0
        for _ in range(n):
            a, b = pairs[rng.randrange(n)]
            sa += a
            sb += b
        mean_a.append(sa / n)
        mean_b.append(sb / n)
    mean_a.sort()
    mean_b.sort()
    return (
        (_quantile(mean_a, 0.025), _quantile(mean_a, 0.975)),
        (_quantile(mean_b, 0.025), _quantile(mean_b, 0.975)),
    )


def evaluate_gate_criteria(
    per_portfolio_diffs: dict[str, list[tuple[float, float]]],
    comparator_cost_totals: dict[str, tuple[float, float]],
    wait_shortfall_rate: float,
    resamples: int,
    seed: int,
) -> GateDecision:
    """Apply the pre-registered V0/G1/G2/G3 rule.

    ``per_portfolio_diffs[K]`` holds ``(dSF_p, dC_p)`` per portfolio (optimizer
    minus comparator ``K``); ``comparator_cost_totals[K]`` is
    ``(sum Cost_opt, sum Cost_K)`` over all pairs.
    """
    v0 = wait_shortfall_rate >= V0_MIN_WAIT_SHORTFALL_RATE
    results: dict[str, ComparatorCriteria] = {}
    failures: list[str] = []
    for comparator, pairs in per_portfolio_diffs.items():
        if not pairs:
            raise ValueError(f"No portfolio differences for comparator {comparator}")
        n = len(pairs)
        mean_dsf = sum(p[0] for p in pairs) / n
        mean_dc = sum(p[1] for p in pairs) / n
        ci_dsf, ci_dc = _bootstrap_ci(pairs, resamples, seed)
        opt_total, comp_total = comparator_cost_totals[comparator]
        cost_change = (opt_total / comp_total - 1.0) if comp_total > 0 else None

        g1 = mean_dsf <= G1_MAX_MEAN_DSF and ci_dsf[1] <= G1_MAX_CI_UPPER_DSF
        g2a = mean_dsf <= G2A_MAX_MEAN_DSF and ci_dsf[1] < 0
        g2b_available = comp_total > 0
        g2b = (
            g2b_available
            and cost_change is not None
            and cost_change <= G2B_MAX_COST_CHANGE + 1e-12
            and ci_dc[1] < 0
        )
        g2 = g2a or g2b
        consistent = sum(
            1 for dsf, dc in pairs if dsf <= G1_MAX_MEAN_DSF and (dc <= 0 or dsf <= -1.0)
        )
        g3_share = consistent / n
        g3 = g3_share >= G3_MIN_SHARE

        reasons: list[str] = []
        if not g1:
            reasons.append(
                f"G1 failed vs {comparator}: mean dSF {mean_dsf:+.3f} days "
                f"(limit +{G1_MAX_MEAN_DSF}), CI upper {ci_dsf[1]:+.3f} (limit +{G1_MAX_CI_UPPER_DSF})"
            )
        if not g2:
            change_text = "n/a (comparator cost 0)" if cost_change is None else f"{cost_change:+.1%}"
            reasons.append(
                f"G2 failed vs {comparator}: (a) mean dSF {mean_dsf:+.3f} days, CI upper "
                f"{ci_dsf[1]:+.3f} (need <= -1.0 and < 0); (b) cost change {change_text}, "
                f"dCost CI upper {ci_dc[1]:+,.0f} INR (need <= -10% and < 0)"
            )
        if not g3:
            reasons.append(
                f"G3 failed vs {comparator}: consistent in {g3_share:.0%} of portfolios (need >= 75%)"
            )
        failures.extend(reasons)
        results[comparator] = ComparatorCriteria(
            comparator=comparator,
            portfolio_count=n,
            mean_dsf=mean_dsf,
            ci_dsf=ci_dsf,
            mean_dcost=mean_dc,
            ci_dcost=ci_dc,
            optimizer_cost_total=opt_total,
            comparator_cost_total=comp_total,
            cost_change=cost_change,
            g1=g1,
            g2a=g2a,
            g2b_available=g2b_available,
            g2b=g2b,
            g2=g2,
            g3_share=g3_share,
            g3=g3,
            passed=g1 and g2 and g3,
            failures=reasons,
        )

    if not v0:
        decision: Literal["GO", "NO-GO", "INVALID"] = "INVALID"
        failures.insert(
            0,
            f"V0 failed: WAIT had a shortfall in {wait_shortfall_rate:.1%} of pairs "
            f"(need >= {V0_MIN_WAIT_SHORTFALL_RATE:.0%})",
        )
    elif results and all(r.passed for r in results.values()):
        decision = "GO"
    else:
        decision = "NO-GO"
    return GateDecision(
        decision=decision,
        v0_wait_shortfall_rate=wait_shortfall_rate,
        v0_pass=v0,
        comparators=results,
        failures=failures,
    )


# ---------------------------------------------------------------------------
# Experiment
# ---------------------------------------------------------------------------


class GateResult(BaseModel):
    metadata: dict
    config: dict
    calibration: dict
    policy_summaries: dict[str, dict]
    per_portfolio: list[dict]
    sensitivity: list[dict]
    optimizer_runtime_by_size: dict[str, float]
    decision: GateDecision
    ablation: GateDecision
    elapsed_seconds: dict[str, float]
    # Portfolios where optimizer and optimizer_finance_only made identical decisions.
    ablation_identical_portfolios: int = 0
    optimizer_follow_up_invoices: int = 0


_METRICS = (
    "shortfall_days",
    "shortfall_amount_days",
    "minimum_cash",
    "financing_cost",
    "follow_up_cost",
    "total_action_cost",
    "unnecessary_financing_amount",
    "unnecessary_financing_cost",
    "liquidity_gained",
)


def _gate_policy_functions(optimizer_config: OptimizerConfig) -> dict[str, Callable]:
    functions = {name: POLICIES[name] for name in GATE_POLICIES if name in POLICIES}
    functions["optimizer"] = make_optimizer(optimizer_config)
    functions["optimizer_finance_only"] = make_optimizer(
        replace(optimizer_config, use_follow_up=False)
    )
    return functions


def _say(progress: Callable[[str], None] | None, message: str) -> None:
    if progress is not None:
        progress(message)


def select_calibration_row(rows: list[dict]) -> tuple[dict, str]:
    """Pre-registered calibration selection rule (pure, so it can be unit-tested).

    Each row has ``risk_quantile``, ``shortfall_penalty_annual_rate``,
    ``mean_shortfall_days``, ``mean_total_action_cost`` and ``qualifies``
    (mean SF <= best comparator mean SF + tolerance). Among qualifying rows the
    lowest mean cost wins; if none qualifies, the lowest mean SF. Ties go to
    lower cost, then smaller q, then smaller rate.
    """
    if not rows:
        raise ValueError("No calibration grid rows")
    qualifying = [row for row in rows if row["qualifies"]]
    if qualifying:
        chosen = min(
            qualifying,
            key=lambda r: (r["mean_total_action_cost"], r["risk_quantile"], r["shortfall_penalty_annual_rate"]),
        )
        return chosen, "lowest mean total action cost among non-inferior configs"
    chosen = min(
        rows,
        key=lambda r: (
            r["mean_shortfall_days"],
            r["mean_total_action_cost"],
            r["risk_quantile"],
            r["shortfall_penalty_annual_rate"],
        ),
    )
    return chosen, "no config non-inferior; lowest mean shortfall days"


def calibrate_optimizer(
    config: GateConfig, progress: Callable[[str], None] | None = None
) -> tuple[OptimizerConfig, dict]:
    """Joint (q, rate) calibration on held-out calibration portfolios.

    Rule: among grid configs with mean optimizer shortfall days <= min over
    comparators + 0.25, pick the lowest mean total action cost; if none
    qualifies, the lowest mean shortfall days. Ties: lower cost, smaller q,
    smaller rate.
    """
    grid = [
        OptimizerConfig(risk_quantile=q, shortfall_penalty_annual_rate=rate)
        for q in config.risk_quantile_grid
        for rate in config.penalty_rate_grid
    ]
    sf_sums = {i: 0.0 for i in range(len(grid))}
    cost_sums = {i: 0.0 for i in range(len(grid))}
    comp_sf = {k: 0.0 for k in GATE_COMPARATORS}
    comp_cost = {k: 0.0 for k in GATE_COMPARATORS}
    pairs = 0
    portfolios = []
    for k, size in enumerate(config.portfolio_sizes):
        seed = config.calibration_seed + k
        invoices, obligations, scenario = generate_gate_portfolio(seed, size)
        portfolios.append({"seed": seed, "size": size})
        actions = {name: POLICIES[name](invoices, obligations, scenario) for name in GATE_COMPARATORS}
        for index, opt_config in enumerate(grid):
            actions[f"grid-{index}"] = make_optimizer(opt_config)(invoices, obligations, scenario)
        for r in range(config.calibration_realizations):
            realized, days = sample_realization(
                invoices,
                scenario,
                realization_seed(config.calibration_seed, k, r),
                config.buyer_shock_probability,
                config.buyer_shock_days,
            )
            outcomes = evaluate_on_realization(invoices, obligations, realized, days, actions)
            pairs += 1
            for name in GATE_COMPARATORS:
                comp_sf[name] += outcomes[name].shortfall_days
                comp_cost[name] += outcomes[name].total_action_cost
            for index in range(len(grid)):
                outcome = outcomes[f"grid-{index}"]
                sf_sums[index] += outcome.shortfall_days
                cost_sums[index] += outcome.total_action_cost
        _say(progress, f"  calibration portfolio seed={seed} size={size} done")

    comparator_means = {
        name: {"mean_shortfall_days": comp_sf[name] / pairs, "mean_total_action_cost": comp_cost[name] / pairs}
        for name in GATE_COMPARATORS
    }
    best_comparator_sf = min(v["mean_shortfall_days"] for v in comparator_means.values())
    rows = []
    for index, opt_config in enumerate(grid):
        mean_sf = sf_sums[index] / pairs
        rows.append(
            {
                "risk_quantile": opt_config.risk_quantile,
                "shortfall_penalty_annual_rate": opt_config.shortfall_penalty_annual_rate,
                "mean_shortfall_days": mean_sf,
                "mean_total_action_cost": cost_sums[index] / pairs,
                "qualifies": mean_sf <= best_comparator_sf + CALIBRATION_SF_TOLERANCE,
            }
        )
    chosen, rule = select_calibration_row(rows)
    selected = OptimizerConfig(
        risk_quantile=chosen["risk_quantile"],
        shortfall_penalty_annual_rate=chosen["shortfall_penalty_annual_rate"],
    )
    for row in rows:
        row["selected"] = row is chosen
    details = {
        "portfolios": portfolios,
        "realizations_per_portfolio": config.calibration_realizations,
        "pairs": pairs,
        "comparators": comparator_means,
        "best_comparator_mean_shortfall_days": best_comparator_sf,
        "tolerance_days": CALIBRATION_SF_TOLERANCE,
        "grid": rows,
        "selection_rule": rule,
        "selected": {
            "risk_quantile": selected.risk_quantile,
            "shortfall_penalty_annual_rate": selected.shortfall_penalty_annual_rate,
        },
    }
    return selected, details


def _summarize_policy(values: dict[str, list[float]], stability: list[float]) -> dict:
    sf = sorted(values["shortfall_days"])
    n = len(sf)
    summary = {
        "pairs": n,
        "mean_shortfall_days": sum(sf) / n,
        "p50_shortfall_days": _quantile(sf, 0.5),
        "p90_shortfall_days": _quantile(sf, 0.9),
        "share_pairs_with_shortfall": sum(1 for v in sf if v > 0) / n,
    }
    for metric in _METRICS[1:]:
        summary[f"mean_{metric}"] = sum(values[metric]) / n
    summary["mean_decision_stability"] = sum(stability) / len(stability) if stability else 1.0
    return summary


def run_gate(
    config: GateConfig,
    metadata: dict | None = None,
    progress: Callable[[str], None] | None = None,
    pair_rows: list[dict] | None = None,
) -> GateResult:
    """Run calibration, the paired main run, stability and sensitivity.

    ``pair_rows`` (optional) is filled with one row per (portfolio,
    realization, policy) for ``pairs.csv``.
    """
    elapsed: dict[str, float] = {}
    started = time.perf_counter()
    _say(progress, "Phase 1/4: calibration on held-out seeds")
    optimizer_config, calibration = calibrate_optimizer(config, progress)
    elapsed["calibration"] = time.perf_counter() - started
    _say(
        progress,
        f"  selected q={optimizer_config.risk_quantile} rate={optimizer_config.shortfall_penalty_annual_rate} "
        f"({elapsed['calibration']:.1f}s)",
    )

    functions = _gate_policy_functions(optimizer_config)
    portfolio_count = config.portfolios_per_size * len(config.portfolio_sizes)
    per_pair: dict[str, dict[str, list[float]]] = {
        name: {metric: [] for metric in _METRICS} for name in GATE_POLICIES
    }
    per_portfolio_means: list[dict[str, dict[str, float]]] = []
    stability: dict[str, list[float]] = {name: [] for name in GATE_POLICIES}
    runtime_by_size: dict[int, list[float]] = {}
    sensitivity_acc: dict[tuple[str, int], list[tuple[int, float]]] = {}
    per_portfolio_rows: list[dict] = []
    wait_pairs_with_shortfall = 0
    total_pairs = 0
    shocks = (0, *config.sensitivity_shocks)
    main_time = stability_time = sensitivity_time = decide_time = 0.0
    identical_portfolios = 0
    optimizer_follow_ups = 0

    _say(progress, f"Phase 2/4: main run ({portfolio_count} portfolios x {config.realizations} realizations)")
    for p in range(portfolio_count):
        seed = config.seed + p
        size = config.portfolio_sizes[p % len(config.portfolio_sizes)]
        invoices, obligations, scenario = generate_gate_portfolio(seed, size)

        t0 = time.perf_counter()
        actions: dict[str, list] = {}
        for name in GATE_POLICIES:
            t_policy = time.perf_counter()
            actions[name] = functions[name](invoices, obligations, scenario)
            if name == "optimizer":
                runtime_by_size.setdefault(size, []).append(time.perf_counter() - t_policy)
        decide_time += time.perf_counter() - t0
        if actions["optimizer"] == actions["optimizer_finance_only"]:
            identical_portfolios += 1
        optimizer_follow_ups += sum(1 for a in actions["optimizer"] if a.action == "FOLLOW_UP")

        t0 = time.perf_counter()
        sums = {name: {metric: 0.0 for metric in _METRICS} for name in GATE_POLICIES}
        for r in range(config.realizations):
            realized, days = sample_realization(
                invoices,
                scenario,
                realization_seed(config.seed, p, r),
                config.buyer_shock_probability,
                config.buyer_shock_days,
            )
            outcomes = evaluate_on_realization(invoices, obligations, realized, days, actions)
            total_pairs += 1
            if outcomes["wait"].shortfall_days > 0:
                wait_pairs_with_shortfall += 1
            for name, outcome in outcomes.items():
                for metric in _METRICS:
                    value = getattr(outcome, metric)
                    per_pair[name][metric].append(value)
                    sums[name][metric] += value
                if pair_rows is not None:
                    row = {"portfolio": p, "portfolio_seed": seed, "size": size, "realization": r}
                    row.update(outcome.model_dump())
                    pair_rows.append(row)
        means = {
            name: {metric: sums[name][metric] / config.realizations for metric in _METRICS}
            for name in GATE_POLICIES
        }
        per_portfolio_means.append(means)
        main_time += time.perf_counter() - t0

        t0 = time.perf_counter()
        portfolio_stability = {}
        for name in GATE_POLICIES:
            value = decision_stability(functions[name], invoices, obligations, scenario, actions[name])
            stability[name].append(value)
            portfolio_stability[name] = value
        stability_time += time.perf_counter() - t0

        t0 = time.perf_counter()
        for shock in shocks:
            for r in range(config.sensitivity_realizations):
                realized, days = sample_realization(
                    invoices,
                    scenario,
                    realization_seed(config.seed, p, r),
                    0.0,
                    config.buyer_shock_days,
                    extra_shock_days=shock,
                )
                outcomes = evaluate_on_realization(invoices, obligations, realized, days, actions)
                for name, outcome in outcomes.items():
                    sensitivity_acc.setdefault((name, shock), []).append(
                        (outcome.shortfall_days, outcome.minimum_cash)
                    )
        sensitivity_time += time.perf_counter() - t0

        per_portfolio_rows.append(
            {
                "portfolio": p,
                "seed": seed,
                "size": size,
                "opening_cash": scenario.opening_cash,
                "minimum_cash_buffer": scenario.minimum_cash_buffer,
                "receivables": sum(i.amount for i in invoices),
                "follow_up_success_probability": scenario.follow_up_success_probability,
                "means": means,
                "stability": portfolio_stability,
                "diffs": {
                    comparator: {
                        "dSF": means["optimizer"]["shortfall_days"] - means[comparator]["shortfall_days"],
                        "dCost": means["optimizer"]["total_action_cost"] - means[comparator]["total_action_cost"],
                    }
                    for comparator in GATE_COMPARATORS
                },
                "diffs_finance_only": {
                    comparator: {
                        "dSF": means["optimizer_finance_only"]["shortfall_days"] - means[comparator]["shortfall_days"],
                        "dCost": means["optimizer_finance_only"]["total_action_cost"]
                        - means[comparator]["total_action_cost"],
                    }
                    for comparator in GATE_COMPARATORS
                },
            }
        )
        _say(progress, f"  portfolio {p + 1}/{portfolio_count} seed={seed} size={size} done")

    elapsed["decisions"] = decide_time
    elapsed["main_run"] = main_time
    elapsed["stability"] = stability_time
    elapsed["sensitivity"] = sensitivity_time

    _say(progress, "Phase 3/4: summaries and sensitivity")
    summaries = {name: _summarize_policy(per_pair[name], stability[name]) for name in GATE_POLICIES}
    sensitivity = []
    for shock in shocks:
        for name in GATE_POLICIES:
            values = sensitivity_acc.get((name, shock), [])
            n = len(values) or 1
            sensitivity.append(
                {
                    "shock_days": shock,
                    "policy": name,
                    "pairs": len(values),
                    "mean_shortfall_days": sum(v[0] for v in values) / n,
                    "share_pairs_with_shortfall": sum(1 for v in values if v[0] > 0) / n,
                    "mean_minimum_cash": sum(v[1] for v in values) / n,
                }
            )

    _say(progress, "Phase 4/4: bootstrap and decision")
    t0 = time.perf_counter()
    wait_rate = wait_pairs_with_shortfall / total_pairs if total_pairs else 0.0

    def decide(optimizer_name: str) -> GateDecision:
        diffs = {
            comparator: [
                (
                    means[optimizer_name]["shortfall_days"] - means[comparator]["shortfall_days"],
                    means[optimizer_name]["total_action_cost"] - means[comparator]["total_action_cost"],
                )
                for means in per_portfolio_means
            ]
            for comparator in GATE_COMPARATORS
        }
        totals = {
            comparator: (
                sum(per_pair[optimizer_name]["total_action_cost"]),
                sum(per_pair[comparator]["total_action_cost"]),
            )
            for comparator in GATE_COMPARATORS
        }
        return evaluate_gate_criteria(diffs, totals, wait_rate, config.bootstrap_resamples, config.seed)

    decision = decide("optimizer")
    ablation = decide("optimizer_finance_only")
    elapsed["bootstrap"] = time.perf_counter() - t0
    elapsed["total"] = time.perf_counter() - started

    meta = dict(metadata or {})
    meta.setdefault("policy_version", POLICY_VERSION)
    meta.setdefault("model_version", MODEL_VERSION)
    meta["portfolio_count"] = portfolio_count
    meta["pairs"] = total_pairs
    meta["optimizer_config"] = {
        "risk_quantile": optimizer_config.risk_quantile,
        "shortfall_penalty_annual_rate": optimizer_config.shortfall_penalty_annual_rate,
        "use_follow_up": optimizer_config.use_follow_up,
        "safety_margin_fraction": optimizer_config.safety_margin_fraction,
    }
    return GateResult(
        metadata=meta,
        config=config.to_dict(),
        calibration=calibration,
        policy_summaries=summaries,
        per_portfolio=per_portfolio_rows,
        sensitivity=sensitivity,
        optimizer_runtime_by_size={
            str(size): statistics.fmean(values) for size, values in sorted(runtime_by_size.items())
        },
        decision=decision,
        ablation=ablation,
        elapsed_seconds=elapsed,
        ablation_identical_portfolios=identical_portfolios,
        optimizer_follow_up_invoices=optimizer_follow_ups,
    )


# ---------------------------------------------------------------------------
# Rendering (ASCII-safe; amounts in INR)
# ---------------------------------------------------------------------------


def _inr(value: float) -> str:
    return f"{value:,.0f}"


def _criteria_table(decision: GateDecision) -> list[str]:
    lines = [
        "| Comparator | mean dSF (days) | 95% CI dSF | mean dCost (INR) | 95% CI dCost | Cost change | G1 | G2 | G3 (share) | Pass |",
        "|---|---:|---:|---:|---:|---:|:-:|:-:|:-:|:-:|",
    ]
    for name, c in decision.comparators.items():
        change = "n/a" if c.cost_change is None else f"{c.cost_change:+.1%}"
        g2 = ("yes" if c.g2 else "no") + (" (a)" if c.g2a else "") + (" (b)" if c.g2b else "")
        lines.append(
            f"| {name} | {c.mean_dsf:+.2f} | [{c.ci_dsf[0]:+.2f}, {c.ci_dsf[1]:+.2f}] "
            f"| {c.mean_dcost:+,.0f} | [{c.ci_dcost[0]:+,.0f}, {c.ci_dcost[1]:+,.0f}] | {change} "
            f"| {'yes' if c.g1 else 'no'} | {g2} | {'yes' if c.g3 else 'no'} ({c.g3_share:.0%}) "
            f"| {'PASS' if c.passed else 'FAIL'} |"
        )
    return lines


def gate_cost_caveat(decision: GateDecision) -> str | None:
    """Plain statement of the cost trade-off behind a decision, or None if there is none.

    G2 option (a) and G3 accept any cost increase once shortfall falls by at
    least one day, so a GO can coexist with a much higher action cost. This
    names the comparators against which the optimizer was more expensive.
    """
    costlier = [
        (name, c.cost_change)
        for name, c in decision.comparators.items()
        if (c.cost_change is None and c.optimizer_cost_total > 0)
        or (c.cost_change is not None and c.cost_change > 0)
    ]
    if not costlier:
        return None
    changes = [change for _, change in costlier if change is not None]
    span = ""
    if changes:
        low, high = min(changes), max(changes)
        span = f" ({low:+.1%})" if low == high else f" ({low:+.1%} to {high:+.1%})"
    names = ", ".join(f"`{name}`" for name, _ in costlier)
    return (
        f"**Cost caveat:** the optimizer's total action cost was higher than {len(costlier)} of "
        f"{len(decision.comparators)} comparators{span}: {names}. Against these it passed G2 through "
        "lower shortfall days only (option a); the pre-registered criteria accept a cost increase whenever "
        "shortfall falls by at least one day."
    )


def render_gate_markdown(result: GateResult) -> str:
    d = result.decision
    a = result.ablation
    meta = result.metadata
    lines: list[str] = [
        "# Implementation Gate Result",
        "",
        f"Decision: **{d.decision}**",
        "",
        f"- Experiment: `{meta.get('experiment_id', 'n/a')}`",
        f"- Protocol: `docs/implementation-gate-protocol.md` (SHA-256 `{meta.get('protocol_sha256', 'n/a')}`)",
        f"- Commit: `{meta.get('commit_sha') or 'unknown'}`; working tree dirty: `{meta.get('working_tree_dirty')}`",
        f"- Source SHA-256: `{meta.get('source_sha256', 'n/a')}`",
        f"- Policy version: `{meta.get('policy_version')}`; model version: `{meta.get('model_version')}`",
        f"- Portfolios: {meta.get('portfolio_count')}; paired (portfolio, realization) units: {meta.get('pairs')}",
        f"- Calibrated optimizer: q = {meta['optimizer_config']['risk_quantile']}, "
        f"penalty rate = {meta['optimizer_config']['shortfall_penalty_annual_rate']}/yr",
        "",
        "## What the decision means",
        "",
    ]
    if d.decision == "GO":
        lines.append(
            "The optimizer met V0 and G1, G2 and G3 against every comparator on this synthetic protocol. "
            "This licenses continued build-out of the research prototype; it is not evidence of real-world performance."
        )
        caveat = gate_cost_caveat(d)
        if caveat:
            lines += ["", caveat]
    elif d.decision == "NO-GO":
        lines.append(
            "The optimizer did not meet every pre-registered criterion against every comparator. "
            "Under the protocol, application build-out beyond the research prototype stops. "
            "Further objective or model changes require a new protocol version and a new run."
        )
    else:
        lines.append(
            "The run is INVALID: the validity check V0 failed "
            f"(WAIT shortfall rate {d.v0_wait_shortfall_rate:.1%}, needed >= {V0_MIN_WAIT_SHORTFALL_RATE:.0%}). "
            "No GO/NO-GO is issued."
        )
    lines += [
        "",
        "## Criteria",
        "",
        f"- V0 validity: WAIT had at least one shortfall day in {d.v0_wait_shortfall_rate:.1%} of pairs "
        f"({'pass' if d.v0_pass else 'FAIL'}; need >= {V0_MIN_WAIT_SHORTFALL_RATE:.0%}).",
        "- d = optimizer minus comparator, per portfolio (mean over realizations); CI = 95% percentile bootstrap over portfolios.",
        "",
        *_criteria_table(d),
        "",
    ]
    if d.failures:
        lines += ["### Failed criteria", ""] + [f"- {f}" for f in d.failures] + [""]

    lines += [
        "## Ablation: optimizer_finance_only",
        "",
        f"Same statistics with follow-ups disabled. Ablation decision: **{a.decision}**.",
        "",
        *_criteria_table(a),
        "",
    ]
    portfolio_total = int(meta.get("portfolio_count") or 0)
    lines.append(
        f"Optimizer and ablation decisions were identical in {result.ablation_identical_portfolios} of "
        f"{portfolio_total} portfolios; the optimizer planned {result.optimizer_follow_up_invoices} follow-ups in total."
    )
    lines.append("")
    if portfolio_total and result.ablation_identical_portfolios == portfolio_total:
        lines.append(
            "Follow-up not exercised in this gate (success probability below planning quantile); "
            "ablation is uninformative."
        )
    elif d.decision == "GO":
        dep = "does not depend" if a.decision == "GO" else "depends"
        lines.append(f"The GO {dep} on follow-up actions.")
    else:
        lines.append(
            "The main decision is not GO, so there is no GO whose dependence on follow-up needs to be assessed."
        )
    lines += ["", "## Policy summary (main run, all pairs)", ""]
    lines += [
        "| Policy | mean SF days | p50 | p90 | share with SF | mean SF amount-days | mean min cash | mean financing cost | mean follow-up cost | mean total cost | mean unnecessary financing (amount / cost) | mean liquidity gained | mean stability |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in result.policy_summaries.items():
        lines.append(
            f"| {name} | {s['mean_shortfall_days']:.2f} | {s['p50_shortfall_days']:.1f} | {s['p90_shortfall_days']:.1f} "
            f"| {s['share_pairs_with_shortfall']:.1%} | {_inr(s['mean_shortfall_amount_days'])} | {_inr(s['mean_minimum_cash'])} "
            f"| {_inr(s['mean_financing_cost'])} | {_inr(s['mean_follow_up_cost'])} | {_inr(s['mean_total_action_cost'])} "
            f"| {_inr(s['mean_unnecessary_financing_amount'])} / {_inr(s['mean_unnecessary_financing_cost'])} "
            f"| {_inr(s['mean_liquidity_gained'])} | {s['mean_decision_stability']:.2f} |"
        )
    lines += ["", "Amounts are INR. SF = cash-shortfall days (closing balance below the buffer).", ""]

    cal = result.calibration
    lines += [
        "## Calibration (held-out seeds)",
        "",
        f"- Portfolios: {', '.join(str(p['seed']) + ' (' + str(p['size']) + ')' for p in cal['portfolios'])}; "
        f"{cal['realizations_per_portfolio']} realizations each, buyer shocks on.",
        f"- Best comparator mean SF: {cal['best_comparator_mean_shortfall_days']:.3f} days; tolerance +{cal['tolerance_days']} days.",
        f"- Selection: {cal['selection_rule']}.",
        "",
        "| q | penalty rate /yr | mean SF days | mean total cost (INR) | non-inferior | selected |",
        "|---:|---:|---:|---:|:-:|:-:|",
    ]
    for row in cal["grid"]:
        lines.append(
            f"| {row['risk_quantile']} | {row['shortfall_penalty_annual_rate']} | {row['mean_shortfall_days']:.3f} "
            f"| {_inr(row['mean_total_action_cost'])} | {'yes' if row['qualifies'] else 'no'} | {'**yes**' if row['selected'] else ''} |"
        )
    lines += ["", "| Comparator (calibration) | mean SF days | mean total cost (INR) |", "|---|---:|---:|"]
    for name, row in cal["comparators"].items():
        lines.append(f"| {name} | {row['mean_shortfall_days']:.3f} | {_inr(row['mean_total_action_cost'])} |")

    lines += [
        "",
        "## Sensitivity to unmodeled delay shocks (reported, not a criterion)",
        "",
        "Decisions unchanged; every payment shifted by the shock; buyer shocks off; first "
        f"{result.config['sensitivity_realizations']} realization seeds per portfolio.",
        "",
        "| Shock (days) | Policy | mean SF days | share with SF | mean min cash (INR) |",
        "|---:|---|---:|---:|---:|",
    ]
    for row in result.sensitivity:
        lines.append(
            f"| {row['shock_days']} | {row['policy']} | {row['mean_shortfall_days']:.2f} "
            f"| {row['share_pairs_with_shortfall']:.1%} | {_inr(row['mean_minimum_cash'])} |"
        )
    lines += ["", "## Optimizer runtime by portfolio size", "", "| Invoices | mean seconds per decision |", "|---:|---:|"]
    for size, seconds in result.optimizer_runtime_by_size.items():
        lines.append(f"| {size} | {seconds:.3f} |")
    lines += ["", "## Elapsed time per phase", "", "| Phase | seconds |", "|---|---:|"]
    for phase, seconds in result.elapsed_seconds.items():
        lines.append(f"| {phase} | {seconds:.1f} |")
    lines += [
        "",
        "## Limitations",
        "",
        "- Synthetic data only: realizations are drawn from the same distribution family as the planning model. "
        "Unmodeled buyer shocks and the extra-shock sensitivity are the only mitigations.",
        "- Static decisions: every action is taken on day 0; no re-decisions during the 13 weeks.",
        "- No real data: no real payment histories, financing terms or MSME cash books were used.",
        "- No commits at run time: the run is identified by the protocol SHA-256, source SHA-256 and "
        "the dirty working-tree flag rather than a clean commit.",
        "- The percentile bootstrap over a small number of portfolio clusters can under-cover; G3 is the robustness guard.",
        "",
        "## Full configuration",
        "",
        "```",
        *[f"{key} = {value}" for key, value in result.config.items()],
        "```",
        "",
    ]
    return "\n".join(lines)
