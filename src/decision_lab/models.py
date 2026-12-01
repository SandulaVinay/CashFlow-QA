from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


ActionType = Literal["WAIT", "FOLLOW_UP", "FINANCE_TREDS", "FINANCE_OTHER"]

# Input models reject NaN and +/-inf (for example JSON `NaN`/`Infinity` sent to the
# API): they would poison the cash ledger and make the JSON response unserialisable.
_FINITE_ONLY = ConfigDict(allow_inf_nan=False)


class Invoice(BaseModel):
    model_config = _FINITE_ONLY

    invoice_id: str
    buyer_id: str
    invoice_date: date
    due_date: date
    amount: float = Field(gt=0)
    historical_avg_delay_days: float = Field(ge=0)
    historical_delay_std_days: float = Field(ge=0)
    historical_late_rate: float = Field(ge=0, le=1)
    eligible_for_treds: bool = True
    history_invoice_count: int | None = Field(default=None, ge=0)


class Obligation(BaseModel):
    model_config = _FINITE_ONLY

    date: date
    category: str
    amount: float = Field(gt=0)


class FinancingOffer(BaseModel):
    model_config = _FINITE_ONLY

    source: Literal["TReDS", "OD", "OTHER"]
    annual_rate: float = Field(ge=0)
    fee_rate: float = Field(ge=0)
    advance_rate: float = Field(gt=0, le=1)
    max_amount: float = Field(gt=0)
    # Portfolio-wide cap on the total day-0 advances drawn from this source.
    # ``max_amount`` remains the per-invoice cap. ``None`` means unlimited.
    facility_limit: float | None = Field(default=None, gt=0)


class Scenario(BaseModel):
    model_config = _FINITE_ONLY

    as_of_date: date
    opening_cash: float
    minimum_cash_buffer: float = Field(ge=0)
    horizon_days: int = Field(default=91, ge=1, le=365)
    follow_up_acceleration_days: int = Field(default=10, ge=0)
    payment_delay_shock_days: int = Field(default=0, ge=0)
    follow_up_success_probability: float = Field(default=1.0, ge=0, le=1)
    follow_up_cost_per_invoice: float = Field(default=0.0, ge=0)
    seed: int = 42
    financing_offers: list[FinancingOffer]


class ActionDecision(BaseModel):
    invoice_id: str
    action: ActionType
    financing_source: str | None = None


class DailyCashPoint(BaseModel):
    day: int
    date: date
    opening_cash: float
    collections: float
    residual_release: float
    financing_inflow: float
    obligations: float
    financing_cost: float
    financing_repayment: float = 0.0
    follow_up_cost: float = 0.0
    closing_cash: float


class SimulationMetrics(BaseModel):
    minimum_cash: float
    maximum_cash: float
    ending_cash: float
    cash_shortfall_days: int
    cash_shortfall_amount_days: float
    financing_cost: float
    financing_interest: float
    financing_fees: float
    financed_amount: float
    residual_receivable: float
    accelerated_receivables: float
    financed_invoice_count: int
    follow_up_invoice_count: int
    follow_up_cost: float = 0.0
    outstanding_financing_at_horizon: float = 0.0
    # ending_cash minus OD/OTHER advances still outstanding after the horizon.
    ending_cash_net_of_outstanding_financing: float = 0.0


class SimulationResult(BaseModel):
    policy: str
    actions: list[ActionDecision]
    metrics: SimulationMetrics
    cash_curve: list[DailyCashPoint]
    scenario_seed: int
