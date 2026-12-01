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
from .policies import OVERFINANCING_POLICIES, POLICIES, OptimizerConfig, make_optimizer

GATE_COMPARATORS = (
    "largest_first",
    "earliest_due_first",
    "highest_delay_risk_first",
    "cash_threshold",
    "follow_up_plus_largest_first",
)
GATE_POLICIES = ("wait", "follow_up_all", *GATE_COMPARATORS, "optimizer", "optimizer_finance_only")

# Protocol v2 (docs/implementation-gate-protocol-v2.md)
GATE_V2_OVERFINANCING_COMPARATORS = ("finance_all_feasible", "treds_all_feasible")
GATE_V2_COMPARATORS = (*GATE_COMPARATORS, *GATE_V2_OVERFINANCING_COMPARATORS)
SHORTFALL_PRICE_PRIMARY = 0.36
SHORTFALL_PRICES_ROBUSTNESS = (0.24, 0.60)
E3_MIN_SHARE = 0.75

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
    # Protocol selection. Defaults are protocol v1 so GateConfig() stays the v1 official config.
    protocol_version: Literal["v1", "v2"] = "v1"
    comparators: tuple[str, ...] = GATE_COMPARATORS
    follow_up_success_range: tuple[float, float] = (0.3, 0.7)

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


def gate_config_v2() -> GateConfig:
    """Official protocol v2 configuration (docs/implementation-gate-protocol-v2.md)."""
    return GateConfig(
        seed=20261215,
        calibration_seed=20261115,
        penalty_rate_grid=(0.36, 1.0, 4.0, 16.0),
        protocol_version="v2",
        comparators=GATE_V2_COMPARATORS,
        follow_up_success_range=(0.4, 0.95),
    )


def quick_gate_config_v2() -> GateConfig:
    """Tiny protocol v2 configuration for tests and smoke runs (never a decision)."""
    return replace(
        quick_gate_config(),
        protocol_version="v2",
        comparators=GATE_V2_COMPARATORS,
        follow_up_success_range=(0.4, 0.95),
    )


def gate_policies(config: GateConfig) -> tuple[str, ...]:
    """Every policy decided and evaluated in a gate run, in report order."""
    return ("wait", "follow_up_all", *config.comparators, "optimizer", "optimizer_finance_only")


def guard_comparators(config: GateConfig) -> tuple[str, ...]:
    """Comparators that liquidity non-inferiority (v1 G1 / v2 L1) applies to."""
    return tuple(name for name in config.comparators if name not in GATE_V2_OVERFINANCING_COMPARATORS)


def economic_cost(total_action_cost: float, shortfall_amount_days: float, price: float) -> float:
    """Protocol v2 total economic cost J_r = action cost + (r/365) * shortfall rupee-days."""
    return total_action_cost + price / 365.0 * shortfall_amount_days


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


class ComparatorCriteriaV2(BaseModel):
    comparator: str
    role: Literal["guard", "over-financing"]
    portfolio_count: int
    mean_dj_primary: float
    ci_dj_primary: tuple[float, float]
    mean_dj_robustness: dict[str, float]  # price (as text) -> mean dJ
    e3_share: float
    mean_dsf: float
    ci_dsf: tuple[float, float]
    e1: bool
    e2: bool
    e3: bool
    l1_applies: bool
    l1: bool
    passed: bool
    failures: list[str] = Field(default_factory=list)


class GateDecisionV2(BaseModel):
    protocol_version: Literal["v2"] = "v2"
    decision: Literal["GO", "NO-GO", "INVALID"]
    v0_wait_shortfall_rate: float
    v0_pass: bool
    shortfall_price_primary: float
    shortfall_prices_robustness: tuple[float, ...]
    comparators: dict[str, ComparatorCriteriaV2]
    failures: list[str]


def evaluate_gate_criteria_v2(
    per_portfolio_diffs: dict[str, list[dict[str, float]]],
    guard: tuple[str, ...],
    wait_shortfall_rate: float,
    resamples: int,
    seed: int,
) -> GateDecisionV2:
    """Apply the pre-registered protocol v2 rule (V0, E1-E3 for all, L1 for guard comparators).

    ``per_portfolio_diffs[K]`` holds one dict per portfolio with ``dSF`` and
    ``dJ@<price>`` (optimizer minus comparator ``K``) for the primary and every
    robustness price, e.g. ``{"dSF": -1.2, "dJ@0.36": -500.0, ...}``.
    """
    v0 = wait_shortfall_rate >= V0_MIN_WAIT_SHORTFALL_RATE
    primary_key = f"dJ@{SHORTFALL_PRICE_PRIMARY}"
    results: dict[str, ComparatorCriteriaV2] = {}
    failures: list[str] = []
    for comparator, rows in per_portfolio_diffs.items():
        if not rows:
            raise ValueError(f"No portfolio differences for comparator {comparator}")
        n = len(rows)
        pairs = [(row[primary_key], row["dSF"]) for row in rows]
        ci_dj, ci_dsf = _bootstrap_ci(pairs, resamples, seed)
        mean_dj = sum(p[0] for p in pairs) / n
        mean_dsf = sum(p[1] for p in pairs) / n
        robustness = {
            str(price): sum(row[f"dJ@{price}"] for row in rows) / n for price in SHORTFALL_PRICES_ROBUSTNESS
        }
        e1 = mean_dj < 0 and ci_dj[1] < 0
        e2 = all(value < 0 for value in robustness.values())
        e3_share = sum(1 for row in rows if row[primary_key] <= 0) / n
        e3 = e3_share >= E3_MIN_SHARE
        l1_applies = comparator in guard
        l1 = (mean_dsf <= G1_MAX_MEAN_DSF and ci_dsf[1] <= G1_MAX_CI_UPPER_DSF) if l1_applies else True

        reasons: list[str] = []
        if not e1:
            reasons.append(
                f"E1 failed vs {comparator}: mean dJ(r={SHORTFALL_PRICE_PRIMARY}) {mean_dj:+,.0f} INR, "
                f"CI upper {ci_dj[1]:+,.0f} (need both < 0)"
            )
        if not e2:
            shown = ", ".join(f"r={price}: {value:+,.0f}" for price, value in robustness.items())
            reasons.append(f"E2 failed vs {comparator}: mean dJ {shown} INR (need all < 0)")
        if not e3:
            reasons.append(
                f"E3 failed vs {comparator}: dJ <= 0 in {e3_share:.0%} of portfolios (need >= {E3_MIN_SHARE:.0%})"
            )
        if not l1:
            reasons.append(
                f"L1 failed vs {comparator}: mean dSF {mean_dsf:+.3f} days (limit +{G1_MAX_MEAN_DSF}), "
                f"CI upper {ci_dsf[1]:+.3f} (limit +{G1_MAX_CI_UPPER_DSF})"
            )
        failures.extend(reasons)
        results[comparator] = ComparatorCriteriaV2(
            comparator=comparator,
            role="guard" if l1_applies else "over-financing",
            portfolio_count=n,
            mean_dj_primary=mean_dj,
            ci_dj_primary=ci_dj,
            mean_dj_robustness=robustness,
            e3_share=e3_share,
            mean_dsf=mean_dsf,
            ci_dsf=ci_dsf,
            e1=e1,
            e2=e2,
            e3=e3,
            l1_applies=l1_applies,
            l1=l1,
            passed=e1 and e2 and e3 and l1,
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
    return GateDecisionV2(
        decision=decision,
        v0_wait_shortfall_rate=wait_shortfall_rate,
        v0_pass=v0,
        shortfall_price_primary=SHORTFALL_PRICE_PRIMARY,
        shortfall_prices_robustness=SHORTFALL_PRICES_ROBUSTNESS,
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
    decision: GateDecision | GateDecisionV2
    ablation: GateDecision | GateDecisionV2
    elapsed_seconds: dict[str, float]
    # Portfolios where optimizer and optimizer_finance_only made identical decisions.
    ablation_identical_portfolios: int = 0
    optimizer_follow_up_invoices: int = 0
    # Portfolios where the optimizer planned at least one follow-up (reported for v2).
    optimizer_follow_up_portfolios: int = 0
    # v1-style shortfall/cost criteria, reported alongside a v2 decision (not a criterion there).
    v1_style_reference: GateDecision | None = None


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
    functions.update(OVERFINANCING_POLICIES)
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


def select_calibration_row_v2(rows: list[dict]) -> tuple[dict, str]:
    """Protocol v2 calibration selection rule (pure).

    Each row has ``risk_quantile``, ``shortfall_penalty_annual_rate``,
    ``mean_j_primary`` (mean J at the primary shortfall price) and
    ``qualifies`` (mean SF <= best guard comparator mean SF + tolerance).
    Among qualifying rows the lowest mean J wins; if none qualifies, the
    lowest mean J overall. Ties go to smaller q, then smaller rate.
    """
    if not rows:
        raise ValueError("No calibration grid rows")

    def key(r: dict) -> tuple[float, float, float]:
        return (r["mean_j_primary"], r["risk_quantile"], r["shortfall_penalty_annual_rate"])

    qualifying = [row for row in rows if row["qualifies"]]
    if qualifying:
        return min(qualifying, key=key), (
            f"lowest mean J(r={SHORTFALL_PRICE_PRIMARY}) among configs non-inferior on shortfall days"
        )
    return min(rows, key=key), f"no config non-inferior; lowest mean J(r={SHORTFALL_PRICE_PRIMARY})"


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
    v2 = config.protocol_version == "v2"
    comparators = config.comparators
    guard = guard_comparators(config)
    comparator_functions = {**POLICIES, **OVERFINANCING_POLICIES}
    sf_sums = {i: 0.0 for i in range(len(grid))}
    cost_sums = {i: 0.0 for i in range(len(grid))}
    sad_sums = {i: 0.0 for i in range(len(grid))}
    comp_sf = {k: 0.0 for k in comparators}
    comp_cost = {k: 0.0 for k in comparators}
    comp_sad = {k: 0.0 for k in comparators}
    pairs = 0
    portfolios = []
    for k, size in enumerate(config.portfolio_sizes):
        seed = config.calibration_seed + k
        invoices, obligations, scenario = generate_gate_portfolio(
            seed, size, config.follow_up_success_range
        )
        portfolios.append({"seed": seed, "size": size})
        actions = {
            name: comparator_functions[name](invoices, obligations, scenario) for name in comparators
        }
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
            for name in comparators:
                comp_sf[name] += outcomes[name].shortfall_days
                comp_cost[name] += outcomes[name].total_action_cost
                comp_sad[name] += outcomes[name].shortfall_amount_days
            for index in range(len(grid)):
                outcome = outcomes[f"grid-{index}"]
                sf_sums[index] += outcome.shortfall_days
                cost_sums[index] += outcome.total_action_cost
                sad_sums[index] += outcome.shortfall_amount_days
        _say(progress, f"  calibration portfolio seed={seed} size={size} done")

    comparator_means = {}
    for name in comparators:
        row = {"mean_shortfall_days": comp_sf[name] / pairs, "mean_total_action_cost": comp_cost[name] / pairs}
        if v2:
            row["mean_j_primary"] = economic_cost(
                comp_cost[name] / pairs, comp_sad[name] / pairs, SHORTFALL_PRICE_PRIMARY
            )
        comparator_means[name] = row
    best_comparator_sf = min(comparator_means[name]["mean_shortfall_days"] for name in guard)
    rows = []
    for index, opt_config in enumerate(grid):
        mean_sf = sf_sums[index] / pairs
        row = {
            "risk_quantile": opt_config.risk_quantile,
            "shortfall_penalty_annual_rate": opt_config.shortfall_penalty_annual_rate,
            "mean_shortfall_days": mean_sf,
            "mean_total_action_cost": cost_sums[index] / pairs,
            "qualifies": mean_sf <= best_comparator_sf + CALIBRATION_SF_TOLERANCE,
        }
        if v2:
            row["mean_j_primary"] = economic_cost(
                cost_sums[index] / pairs, sad_sums[index] / pairs, SHORTFALL_PRICE_PRIMARY
            )
        rows.append(row)
    chosen, rule = select_calibration_row_v2(rows) if v2 else select_calibration_row(rows)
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
    policies = gate_policies(config)
    portfolio_count = config.portfolios_per_size * len(config.portfolio_sizes)
    per_pair: dict[str, dict[str, list[float]]] = {
        name: {metric: [] for metric in _METRICS} for name in policies
    }
    per_portfolio_means: list[dict[str, dict[str, float]]] = []
    stability: dict[str, list[float]] = {name: [] for name in policies}
    runtime_by_size: dict[int, list[float]] = {}
    sensitivity_acc: dict[tuple[str, int], list[tuple[int, float]]] = {}
    per_portfolio_rows: list[dict] = []
    wait_pairs_with_shortfall = 0
    total_pairs = 0
    shocks = (0, *config.sensitivity_shocks)
    main_time = stability_time = sensitivity_time = decide_time = 0.0
    identical_portfolios = 0
    optimizer_follow_ups = 0
    follow_up_portfolios = 0

    _say(progress, f"Phase 2/4: main run ({portfolio_count} portfolios x {config.realizations} realizations)")
    for p in range(portfolio_count):
        seed = config.seed + p
        size = config.portfolio_sizes[p % len(config.portfolio_sizes)]
        invoices, obligations, scenario = generate_gate_portfolio(seed, size, config.follow_up_success_range)

        t0 = time.perf_counter()
        actions: dict[str, list] = {}
        for name in policies:
            t_policy = time.perf_counter()
            actions[name] = functions[name](invoices, obligations, scenario)
            if name == "optimizer":
                runtime_by_size.setdefault(size, []).append(time.perf_counter() - t_policy)
        decide_time += time.perf_counter() - t0
        if actions["optimizer"] == actions["optimizer_finance_only"]:
            identical_portfolios += 1
        portfolio_follow_ups = sum(1 for a in actions["optimizer"] if a.action == "FOLLOW_UP")
        optimizer_follow_ups += portfolio_follow_ups
        if portfolio_follow_ups:
            follow_up_portfolios += 1

        t0 = time.perf_counter()
        sums = {name: {metric: 0.0 for metric in _METRICS} for name in policies}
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
            for name in policies
        }
        per_portfolio_means.append(means)
        main_time += time.perf_counter() - t0

        t0 = time.perf_counter()
        portfolio_stability = {}
        for name in policies:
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
                    for comparator in config.comparators
                },
                "diffs_finance_only": {
                    comparator: {
                        "dSF": means["optimizer_finance_only"]["shortfall_days"] - means[comparator]["shortfall_days"],
                        "dCost": means["optimizer_finance_only"]["total_action_cost"]
                        - means[comparator]["total_action_cost"],
                    }
                    for comparator in config.comparators
                },
            }
        )
        _say(progress, f"  portfolio {p + 1}/{portfolio_count} seed={seed} size={size} done")

    elapsed["decisions"] = decide_time
    elapsed["main_run"] = main_time
    elapsed["stability"] = stability_time
    elapsed["sensitivity"] = sensitivity_time

    _say(progress, "Phase 3/4: summaries and sensitivity")
    summaries = {name: _summarize_policy(per_pair[name], stability[name]) for name in policies}
    sensitivity = []
    for shock in shocks:
        for name in policies:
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
            for comparator in config.comparators
        }
        totals = {
            comparator: (
                sum(per_pair[optimizer_name]["total_action_cost"]),
                sum(per_pair[comparator]["total_action_cost"]),
            )
            for comparator in config.comparators
        }
        return evaluate_gate_criteria(diffs, totals, wait_rate, config.bootstrap_resamples, config.seed)

    def decide_v2(optimizer_name: str) -> GateDecisionV2:
        prices = (SHORTFALL_PRICE_PRIMARY, *SHORTFALL_PRICES_ROBUSTNESS)

        def row(means: dict[str, dict[str, float]], comparator: str) -> dict[str, float]:
            opt, comp = means[optimizer_name], means[comparator]
            values = {"dSF": opt["shortfall_days"] - comp["shortfall_days"]}
            for price in prices:
                values[f"dJ@{price}"] = economic_cost(
                    opt["total_action_cost"], opt["shortfall_amount_days"], price
                ) - economic_cost(comp["total_action_cost"], comp["shortfall_amount_days"], price)
            return values

        diffs = {
            comparator: [row(means, comparator) for means in per_portfolio_means]
            for comparator in config.comparators
        }
        return evaluate_gate_criteria_v2(
            diffs, guard_comparators(config), wait_rate, config.bootstrap_resamples, config.seed
        )

    v1_reference: GateDecision | None = None
    if config.protocol_version == "v2":
        decision = decide_v2("optimizer")
        ablation = decide_v2("optimizer_finance_only")
        v1_reference = decide("optimizer")
    else:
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
        optimizer_follow_up_portfolios=follow_up_portfolios,
        v1_style_reference=v1_reference,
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


def _criteria_table_v2(decision: GateDecisionV2) -> list[str]:
    robust = list(decision.shortfall_prices_robustness)
    lines = [
        f"| Comparator | role | mean dJ(r={decision.shortfall_price_primary}) (INR) | 95% CI dJ | "
        + " | ".join(f"mean dJ(r={p})" for p in robust)
        + " | E3 share | mean dSF (days) | 95% CI dSF | E1 | E2 | E3 | L1 | Pass |",
        "|---|---|---:|---:|" + "---:|" * len(robust) + "---:|---:|---:|:-:|:-:|:-:|:-:|:-:|",
    ]
    for name, c in decision.comparators.items():
        robust_cells = " | ".join(f"{c.mean_dj_robustness[str(p)]:+,.0f}" for p in robust)
        l1 = ("yes" if c.l1 else "no") if c.l1_applies else "n/a"
        lines.append(
            f"| {name} | {c.role} | {c.mean_dj_primary:+,.0f} | [{c.ci_dj_primary[0]:+,.0f}, {c.ci_dj_primary[1]:+,.0f}] "
            f"| {robust_cells} | {c.e3_share:.0%} | {c.mean_dsf:+.2f} | [{c.ci_dsf[0]:+.2f}, {c.ci_dsf[1]:+.2f}] "
            f"| {'yes' if c.e1 else 'no'} | {'yes' if c.e2 else 'no'} | {'yes' if c.e3 else 'no'} | {l1} "
            f"| {'PASS' if c.passed else 'FAIL'} |"
        )
    return lines


def render_gate_markdown_v2(result: GateResult) -> str:
    d = result.decision
    a = result.ablation
    assert isinstance(d, GateDecisionV2) and isinstance(a, GateDecisionV2)
    meta = result.metadata
    portfolio_total = int(meta.get("portfolio_count") or 0)
    lines: list[str] = [
        "# Implementation Gate Result: Protocol v2 (cost-bounded)",
        "",
        f"Decision: **{d.decision}**",
        "",
        f"- Experiment: `{meta.get('experiment_id', 'n/a')}`",
        f"- Protocol: `docs/implementation-gate-protocol-v2.md` (SHA-256 `{meta.get('protocol_sha256', 'n/a')}`)",
        f"- Commit: `{meta.get('commit_sha') or 'unknown'}`; working tree dirty: `{meta.get('working_tree_dirty')}`",
        f"- Source SHA-256: `{meta.get('source_sha256', 'n/a')}`",
        f"- Policy version: `{meta.get('policy_version')}`; model version: `{meta.get('model_version')}`",
        f"- Portfolios: {portfolio_total}; paired (portfolio, realization) units: {meta.get('pairs')}",
        f"- Calibrated optimizer: q = {meta['optimizer_config']['risk_quantile']}, "
        f"penalty rate = {meta['optimizer_config']['shortfall_penalty_annual_rate']}/yr",
        f"- Shortfall price: primary r = {d.shortfall_price_primary}/yr; robustness r = "
        f"{', '.join(str(p) for p in d.shortfall_prices_robustness)}/yr. "
        "J_r = financing cost + follow-up cost + (r/365) x shortfall rupee-days.",
        "",
        "## What the decision means",
        "",
    ]
    if d.decision == "GO":
        lines.append(
            "The optimizer had lower total economic cost than every comparator, including the two policies that "
            "finance everything, at the primary shortfall price (with a bootstrap CI below zero), at both "
            "robustness prices and in at least 75% of portfolios, and it was not worse on shortfall days than "
            "the five gap-filling baselines. On this synthetic protocol it protects liquidity at an acceptable "
            "cost. This is not evidence of real-world performance."
        )
    elif d.decision == "NO-GO":
        lines.append(
            "The optimizer did not meet every pre-registered v2 criterion against every comparator, so it is "
            "not shown to be cost-efficient on this protocol. Further optimizer work needs a new protocol version "
            "and a new run; the v1 GO (lower shortfall days at higher cost) is unchanged but does not establish "
            "cost efficiency."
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
        "- d = optimizer minus comparator, per portfolio (mean over realizations); CI = 95% paired percentile "
        "bootstrap over portfolios. Negative dJ means the optimizer is cheaper in total economic cost.",
        "- E1-E3 apply to all comparators; L1 (shortfall-day non-inferiority) applies to the guard comparators only.",
        "",
        *_criteria_table_v2(d),
        "",
    ]
    if d.failures:
        lines += ["### Failed criteria", ""] + [f"- {f}" for f in d.failures] + [""]

    lines += [
        "## Follow-up exercise and ablation (reported, not a criterion)",
        "",
        f"The optimizer planned follow-ups in {result.optimizer_follow_up_portfolios} of {portfolio_total} "
        f"portfolios ({result.optimizer_follow_up_invoices} follow-ups in total). Optimizer and "
        f"`optimizer_finance_only` decided identically in {result.ablation_identical_portfolios} of "
        f"{portfolio_total} portfolios.",
        "",
    ]
    if portfolio_total and result.ablation_identical_portfolios == portfolio_total:
        lines.append("Follow-up not exercised in this gate; the ablation is uninformative.")
    else:
        lines.append(f"The ablation is informative. Ablation decision under v2: **{a.decision}**.")
    lines += ["", *_criteria_table_v2(a), ""]

    ref = result.v1_style_reference
    if ref is not None:
        lines += [
            "## v1-style reference (not a v2 criterion)",
            "",
            "The v1 shortfall-day and cost criteria applied to the same pairs, for comparison with the v1 result. "
            f"v1-style outcome on these pairs: **{ref.decision}**.",
            "",
            *_criteria_table(ref),
            "",
        ]
    lines += _common_sections(result)
    return "\n".join(lines)


def render_gate_markdown(result: GateResult) -> str:
    if isinstance(result.decision, GateDecisionV2):
        return render_gate_markdown_v2(result)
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
    lines += _common_sections(result)
    return "\n".join(lines)


def _common_sections(result: GateResult) -> list[str]:
    """Policy summary, calibration, sensitivity, runtime, limitations and config (v1 and v2)."""
    v2 = isinstance(result.decision, GateDecisionV2)
    lines: list[str] = ["", "## Policy summary (main run, all pairs)", ""]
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
    ]
    if v2:
        lines += [
            f"| q | penalty rate /yr | mean SF days | mean total cost (INR) | mean J(r={SHORTFALL_PRICE_PRIMARY}) (INR) | non-inferior | selected |",
            "|---:|---:|---:|---:|---:|:-:|:-:|",
        ]
    else:
        lines += [
            "| q | penalty rate /yr | mean SF days | mean total cost (INR) | non-inferior | selected |",
            "|---:|---:|---:|---:|:-:|:-:|",
        ]
    for row in cal["grid"]:
        j_cell = f" {_inr(row['mean_j_primary'])} |" if v2 else ""
        lines.append(
            f"| {row['risk_quantile']} | {row['shortfall_penalty_annual_rate']} | {row['mean_shortfall_days']:.3f} "
            f"| {_inr(row['mean_total_action_cost'])} |{j_cell} {'yes' if row['qualifies'] else 'no'} | {'**yes**' if row['selected'] else ''} |"
        )
    if v2:
        lines += [
            "",
            f"| Comparator (calibration) | mean SF days | mean total cost (INR) | mean J(r={SHORTFALL_PRICE_PRIMARY}) (INR) |",
            "|---|---:|---:|---:|",
        ]
        for name, row in cal["comparators"].items():
            lines.append(
                f"| {name} | {row['mean_shortfall_days']:.3f} | {_inr(row['mean_total_action_cost'])} "
                f"| {_inr(row['mean_j_primary'])} |"
            )
    else:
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
        "- The percentile bootstrap over a small number of portfolio clusters can under-cover; "
        f"{'E3' if v2 else 'G3'} is the robustness guard.",
    ]
    if v2:
        lines.append(
            "- The shortfall price is an assumption, not a measured rate; E2 checks the conclusion at "
            f"{' and '.join(str(p) for p in SHORTFALL_PRICES_ROBUSTNESS)} a year."
        )
    lines += [
        "",
        "## Full configuration",
        "",
        "```",
        *[f"{key} = {value}" for key, value in result.config.items()],
        "```",
        "",
    ]
    return lines
