from __future__ import annotations

from .models import Invoice, Obligation, Scenario, SimulationResult
from .policies import POLICIES
from .simulator import build_realized_payment_days, simulate, validate_unique_invoice_ids


def compare_policies(
    invoices: list[Invoice],
    obligations: list[Obligation],
    scenario: Scenario,
    policy_names: list[str] | None = None,
    payment_days: dict[str, int] | None = None,
) -> list[SimulationResult]:
    """Decide with each policy and replay all of them on one payment realization.

    ``payment_days`` defaults to ``build_realized_payment_days``. The same dict
    object is passed (as the ``payment_days=`` keyword) to every simulation.
    """
    validate_unique_invoice_ids(invoices)
    names = policy_names or list(POLICIES.keys())
    for name in names:
        if name not in POLICIES:
            raise ValueError(f"Unknown policy: {name}")
    common_payment_days = payment_days or build_realized_payment_days(invoices, scenario)
    results: list[SimulationResult] = []

    for name in names:
        actions = POLICIES[name](invoices, obligations, scenario)
        results.append(
            simulate(
                invoices,
                obligations,
                scenario,
                actions,
                policy_name=name,
                payment_days=common_payment_days,
            )
        )
    return results
