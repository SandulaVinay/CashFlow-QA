from __future__ import annotations

import random
from math import log
from datetime import date, timedelta

from .models import FinancingOffer, Invoice, Obligation, Scenario


def generate_demo(seed: int = 42) -> tuple[list[Invoice], list[Obligation], Scenario]:
    rng = random.Random(seed)
    as_of = date(2026, 10, 1)

    buyers = [
        ("BUYER-A", 0.15, 4.0, 8.0, 0.35),
        ("BUYER-B", 0.65, 18.0, 9.0, 0.45),
        ("BUYER-C", 0.80, 32.0, 15.0, 0.55),
        ("BUYER-D", 0.35, 10.0, 6.0, 0.40),
        ("BUYER-E", 0.90, 24.0, 12.0, 0.65),
        ("BUYER-F", 0.20, 6.0, 5.0, 0.30),
    ]

    invoices: list[Invoice] = []
    for idx in range(12):
        buyer_id, late_rate, avg_delay, std_delay, _ = buyers[idx % len(buyers)]
        due_in = rng.randint(5, 60)
        amount = float(rng.randint(5, 20) * 100_000)
        invoice_date = as_of - timedelta(days=rng.randint(7, 45))
        invoices.append(
            Invoice(
                invoice_id=f"INV-{idx + 1:03d}",
                buyer_id=buyer_id,
                invoice_date=invoice_date,
                due_date=as_of + timedelta(days=due_in),
                amount=amount,
                historical_avg_delay_days=avg_delay,
                historical_delay_std_days=std_delay,
                historical_late_rate=late_rate,
                eligible_for_treds=(idx != 5),
            )
        )

    obligations: list[Obligation] = [
        Obligation(date=as_of + timedelta(days=2), category="Supplier", amount=600_000),
        Obligation(date=as_of + timedelta(days=7), category="Payroll", amount=800_000),
        Obligation(date=as_of + timedelta(days=14), category="Supplier", amount=700_000),
        Obligation(date=as_of + timedelta(days=21), category="Supplier", amount=650_000),
        Obligation(date=as_of + timedelta(days=30), category="Payroll", amount=800_000),
        Obligation(date=as_of + timedelta(days=30), category="Rent", amount=150_000),
        Obligation(date=as_of + timedelta(days=35), category="Tax", amount=900_000),
        Obligation(date=as_of + timedelta(days=45), category="Supplier", amount=750_000),
        Obligation(date=as_of + timedelta(days=60), category="Payroll", amount=800_000),
        Obligation(date=as_of + timedelta(days=65), category="Supplier", amount=750_000),
        Obligation(date=as_of + timedelta(days=75), category="Loan/EMI", amount=500_000),
        Obligation(date=as_of + timedelta(days=90), category="Payroll", amount=800_000),
    ]

    offers = [
        FinancingOffer(
            source="TReDS",
            annual_rate=0.12,
            fee_rate=0.0,
            advance_rate=0.98,
            max_amount=10_000_000,
        ),
        FinancingOffer(
            source="OD",
            annual_rate=0.14,
            fee_rate=0.0,
            advance_rate=1.0,
            max_amount=10_000_000,
        ),
    ]

    scenario = Scenario(
        as_of_date=as_of,
        opening_cash=1_200_000,
        minimum_cash_buffer=1_000_000,
        horizon_days=91,
        follow_up_acceleration_days=10,
        payment_delay_shock_days=5,
        seed=seed,
        financing_offers=offers,
    )

    return invoices, obligations, scenario


def generate_benchmark_case(
    seed: int,
) -> tuple[list[Invoice], list[Obligation], Scenario]:
    """Generate one reproducible synthetic case for controlled policy tests."""
    rng = random.Random(seed)
    as_of = date(2026, 10, 1)
    buyer_count = rng.randint(2, 6)
    buyers = {
        f"BUYER-{index + 1:02d}": (
            rng.uniform(0.05, 0.95),
            rng.uniform(0.0, 45.0),
            rng.uniform(1.0, 24.0),
        )
        for index in range(buyer_count)
    }

    invoices: list[Invoice] = []
    for index in range(rng.randint(3, 16)):
        buyer_id = rng.choice(list(buyers))
        late_rate, avg_delay, delay_std = buyers[buyer_id]
        invoices.append(
            Invoice(
                invoice_id=f"S{seed}-INV-{index + 1:02d}",
                buyer_id=buyer_id,
                invoice_date=as_of - timedelta(days=rng.randint(5, 90)),
                due_date=as_of + timedelta(days=rng.randint(-5, 80)),
                amount=float(rng.randint(50_000, 1_500_000)),
                historical_avg_delay_days=round(avg_delay, 2),
                historical_delay_std_days=round(delay_std, 2),
                historical_late_rate=round(late_rate, 3),
                eligible_for_treds=rng.random() >= 0.1,
            )
        )

    categories = ["Supplier", "Payroll", "Tax", "Rent", "Loan/EMI"]
    obligations = [
        Obligation(
            date=as_of + timedelta(days=rng.randint(0, 91)),
            category=rng.choice(categories),
            amount=float(rng.randint(50_000, 700_000)),
        )
        for _ in range(rng.randint(4, 12))
    ]

    offers = [
        FinancingOffer(
            source="TReDS",
            annual_rate=round(rng.uniform(0.08, 0.24), 4),
            fee_rate=0.0,
            advance_rate=round(rng.uniform(0.9, 1.0), 4),
            max_amount=float(rng.randint(500_000, 3_000_000)),
        ),
        FinancingOffer(
            source="OD",
            annual_rate=round(rng.uniform(0.1, 0.3), 4),
            fee_rate=0.0,
            advance_rate=1.0,
            max_amount=float(rng.randint(500_000, 3_000_000)),
        ),
    ]
    opening_cash = float(rng.randint(200_000, 5_000_000))
    scenario = Scenario(
        as_of_date=as_of,
        opening_cash=opening_cash,
        minimum_cash_buffer=round(opening_cash * rng.uniform(0.2, 0.8), 2),
        horizon_days=91,
        follow_up_acceleration_days=rng.choice([0, 3, 7, 10, 14]),
        payment_delay_shock_days=rng.choice([0, 7, 15, 30]),
        seed=seed,
        financing_offers=offers,
    )
    return invoices, obligations, scenario


GATE_HISTORY_COUNTS = (0, 2, 4, 8, 15, 30, 60)


def generate_gate_portfolio(
    seed: int,
    invoice_count: int,
    follow_up_success_range: tuple[float, float] = (0.3, 0.7),
) -> tuple[list[Invoice], list[Obligation], Scenario]:
    """Synthetic 13-week portfolio for the implementation gate.

    Concentrated buyers (weights ``1/(k+1)``), log-normal amounts, a mix of
    overdue and future due dates, an obligation load close to the receivable
    book, TReDS (advance 1.0, no facility limit) and an OD facility capped at
    15-35% of receivables. Synthetic only.

    ``follow_up_success_range`` is the uniform range of the follow-up success
    probability: (0.3, 0.7) for gate protocol v1, (0.4, 0.95) for v2. The draw
    consumes the same random stream either way, so every other field of a
    portfolio is identical across ranges for the same seed.
    """
    low, high = follow_up_success_range
    if not 0.0 <= low <= high <= 1.0:
        raise ValueError("follow_up_success_range must satisfy 0 <= low <= high <= 1")
    if invoice_count < 1:
        raise ValueError("invoice_count must be at least 1")
    rng = random.Random(seed)
    as_of = date(2026, 10, 1)
    horizon = 91

    buyer_count = max(8, invoice_count // 12)
    buyers = []
    for k in range(buyer_count):
        buyers.append(
            {
                "buyer_id": f"G{seed}-B{k + 1:03d}",
                "late_rate": rng.uniform(0.1, 0.9),
                "avg_delay": rng.uniform(5.0, 45.0),
                "std_delay": rng.uniform(3.0, 20.0),
                "on_treds": rng.random() < 0.6,
                "history_invoice_count": rng.choice(GATE_HISTORY_COUNTS),
            }
        )
    weights = [1.0 / (k + 1) for k in range(buyer_count)]

    invoices: list[Invoice] = []
    for index in range(invoice_count):
        buyer = buyers[rng.choices(range(buyer_count), weights=weights)[0]]
        raw = rng.lognormvariate(log(300_000), 0.8)
        amount = float(round(min(max(raw, 25_000.0), 5_000_000.0), -3))
        due = as_of + timedelta(days=rng.randint(-15, 75))
        term = rng.choice([30, 45, 60, 90])
        # Open invoices are issued on or before as_of_date.
        invoice_date = min(due - timedelta(days=term), as_of)
        invoices.append(
            Invoice(
                invoice_id=f"G{seed}-INV-{index + 1:04d}",
                buyer_id=buyer["buyer_id"],
                invoice_date=invoice_date,
                due_date=due,
                amount=amount,
                historical_avg_delay_days=round(buyer["avg_delay"], 2),
                historical_delay_std_days=round(buyer["std_delay"], 2),
                historical_late_rate=round(buyer["late_rate"], 3),
                eligible_for_treds=buyer["on_treds"],
                history_invoice_count=buyer["history_invoice_count"],
            )
        )

    receivables = sum(invoice.amount for invoice in invoices)
    load = rng.uniform(0.85, 1.15) * receivables
    obligations: list[Obligation] = []

    def add(day: int, category: str, amount: float) -> None:
        obligations.append(
            Obligation(
                date=as_of + timedelta(days=day),
                category=category,
                amount=round(amount, 2),
            )
        )

    for day in (7, 37, 67):
        add(day, "Payroll", 0.30 * load / 3)
    supplier_days = list(range(3, 88, 7))  # 13 weekly dates: 3, 10, ..., 87
    supplier_weights = [rng.uniform(0.7, 1.3) for _ in supplier_days]
    weight_total = sum(supplier_weights)
    for day, weight in zip(supplier_days, supplier_weights):
        add(day, "Supplier", 0.45 * load * weight / weight_total)
    for day in (20, 50, 80):
        add(day, "Tax", 0.15 * load / 3)
    for day in (5, 35, 65):
        add(day, "Loan/EMI", 0.10 * load / 3)
    obligations.sort(key=lambda item: (item.date, item.category))

    opening_cash = round(rng.uniform(0.05, 0.20) * receivables, 2)
    buffer = round(rng.uniform(0.04, 0.10) * receivables, 2)
    offers = [
        FinancingOffer(
            source="TReDS",
            annual_rate=round(rng.uniform(0.08, 0.14), 4),
            fee_rate=0.0,
            advance_rate=1.0,
            max_amount=5_000_000,
        ),
        FinancingOffer(
            source="OD",
            annual_rate=round(rng.uniform(0.11, 0.18), 4),
            fee_rate=0.0,
            advance_rate=round(rng.uniform(0.75, 0.90), 4),
            max_amount=5_000_000,
            facility_limit=round(rng.uniform(0.15, 0.35) * receivables, 2),
        ),
    ]
    scenario = Scenario(
        as_of_date=as_of,
        opening_cash=opening_cash,
        minimum_cash_buffer=buffer,
        horizon_days=horizon,
        follow_up_acceleration_days=rng.choice([3, 7, 10, 14]),
        follow_up_success_probability=round(rng.uniform(low, high), 3),
        follow_up_cost_per_invoice=1_000.0,
        payment_delay_shock_days=0,
        seed=seed,
        financing_offers=offers,
    )
    return invoices, obligations, scenario
