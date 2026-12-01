"""CSV ingestion (WP7): receivables (with history rows), obligations, financing, settings.

Stdlib ``csv`` only. Text is parsed from strings; a leading BOM is stripped.
File loaders read with ``encoding="utf-8-sig", newline=""``. All row errors are
collected (with file name and 1-based data row number) before raising
:class:`IngestionError`.

Leakage rule: a receivable row is *history* only if its ``actual_payment_date``
is on or before ``as_of_date``. Payment dates after ``as_of_date`` are ignored
(the invoice stays open) so that future information never reaches a policy.
"""

from __future__ import annotations

import csv
import io
import math
import statistics
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from .models import FinancingOffer, Invoice, Obligation, Scenario


class IngestionError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class BuyerHistory:
    late_rate: float
    avg_delay_days: float
    std_delay_days: float
    invoice_count: int


DEFAULT_HISTORY = BuyerHistory(late_rate=0.5, avg_delay_days=15.0, std_delay_days=10.0, invoice_count=0)

SETTINGS_DEFAULTS: dict[str, object] = {
    "horizon_days": 91,
    "follow_up_acceleration_days": 10,
    "follow_up_success_probability": 1.0,
    "follow_up_cost_per_invoice": 0.0,
    "payment_delay_shock_days": 0,
    "seed": 42,
}
_SETTINGS_REQUIRED = ("as_of_date", "opening_cash", "minimum_cash_buffer")
_INT_SETTINGS = {"horizon_days", "follow_up_acceleration_days", "payment_delay_shock_days", "seed"}
_FLOAT_SETTINGS = {
    "opening_cash",
    "minimum_cash_buffer",
    "follow_up_success_probability",
    "follow_up_cost_per_invoice",
}


# ---------------------------------------------------------------------------
# Field parsing
# ---------------------------------------------------------------------------


def _rows(text: str, file_name: str, required: tuple[str, ...], errors: list[str]) -> list[dict[str, str]]:
    if text.startswith("﻿"):
        text = text[1:]
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [column for column in required if column not in header]
    if missing:
        errors.append(f"{file_name}: missing required column(s): {', '.join(missing)}")
        return []
    rows: list[dict[str, str]] = []
    for raw in reader:
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if k is not None}
        if not any(row.values()):
            continue
        rows.append(row)
    return rows


def parse_amount(value: str) -> float:
    """Parse amounts such as ``1,00,000``, ``INR 5000`` or ``₹ 2,50,000.50``."""
    cleaned = value.replace("₹", "").replace(",", "").replace(" ", "")
    if cleaned.upper().startswith("INR"):
        cleaned = cleaned[3:]
    if cleaned.upper().startswith("RS."):
        cleaned = cleaned[3:]
    if not cleaned:
        raise ValueError("empty amount")
    return parse_finite_float(cleaned)


def parse_finite_float(value: str) -> float:
    """``float`` that rejects nan and +/-inf."""
    number = float(value.strip())
    if not math.isfinite(number):
        raise ValueError("must be a finite number")
    return number


def parse_fraction(value: str) -> float:
    """A rate written as a fraction (0.11 for 11%). Values above 1 are rejected."""
    number = parse_finite_float(value)
    if number > 1:
        raise ValueError(f"must be a fraction such as {number / 100:g} for {number:g}%, not a percentage")
    return number


def parse_bool(value: str, default: bool = True) -> bool:
    text = value.strip().lower()
    if text == "":
        return default
    if text in {"true", "yes", "y", "1"}:
        return True
    if text in {"false", "no", "n", "0"}:
        return False
    raise ValueError(f"'{value}' is not a boolean (true/false/yes/no/1/0)")


def parse_iso_date(value: str) -> date:
    text = value.strip()
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        raise ValueError(f"'{value}' is not ISO YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"'{value}' is not ISO YYYY-MM-DD") from exc


class _RowContext:
    def __init__(self, file_name: str, row_number: int, errors: list[str]):
        self.file_name = file_name
        self.row_number = row_number
        self.errors = errors
        self.ok = True

    def fail(self, message: str) -> None:
        self.ok = False
        self.errors.append(f"{self.file_name} row {self.row_number}: {message}")

    def get(self, row: dict, column: str, parser, required: bool = True, default=None):
        raw = row.get(column, "")
        if raw == "":
            if required:
                self.fail(f"{column} is required")
            return default
        try:
            return parser(raw)
        except ValueError as exc:
            message = str(exc)
            if parser is parse_iso_date:
                self.fail(f"{column} '{raw}' is not ISO YYYY-MM-DD")
            else:
                self.fail(f"{column} '{raw}' is invalid ({message})")
            return default


# ---------------------------------------------------------------------------
# Parsers
# ---------------------------------------------------------------------------


def parse_settings_csv(text: str) -> dict:
    """``key,value`` rows. Required: as_of_date, opening_cash, minimum_cash_buffer."""
    errors: list[str] = []
    rows = _rows(text, "settings.csv", ("key", "value"), errors)
    settings: dict[str, object] = dict(SETTINGS_DEFAULTS)
    seen: set[str] = set()
    for number, row in enumerate(rows, start=1):
        ctx = _RowContext("settings.csv", number, errors)
        key = row.get("key", "")
        value = row.get("value", "")
        if key in seen:
            ctx.fail(f"duplicate key '{key}'")
            continue
        seen.add(key)
        try:
            if key == "as_of_date":
                settings[key] = parse_iso_date(value)
            elif key in _INT_SETTINGS:
                settings[key] = int(value)
            elif key in _FLOAT_SETTINGS:
                settings[key] = parse_amount(value)
            else:
                ctx.fail(f"unknown setting '{key}'")
        except ValueError:
            if key == "as_of_date":
                ctx.fail(f"as_of_date '{value}' is not ISO YYYY-MM-DD")
            else:
                ctx.fail(f"{key} '{value}' is invalid")
    for key in _SETTINGS_REQUIRED:
        if key not in seen:
            errors.append(f"settings.csv: missing required setting '{key}'")
    if errors:
        raise IngestionError(errors)
    return settings


def parse_financing_csv(text: str) -> list[FinancingOffer]:
    """``source,annual_rate,fee_rate,advance_rate,max_amount[,facility_limit]``."""
    errors: list[str] = []
    rows = _rows(text, "financing.csv", ("source", "annual_rate", "fee_rate", "advance_rate", "max_amount"), errors)
    offers: list[FinancingOffer] = []
    for number, row in enumerate(rows, start=1):
        ctx = _RowContext("financing.csv", number, errors)
        values = {
            "source": row.get("source", ""),
            "annual_rate": ctx.get(row, "annual_rate", parse_fraction),
            "fee_rate": ctx.get(row, "fee_rate", parse_fraction),
            "advance_rate": ctx.get(row, "advance_rate", parse_fraction),
            "max_amount": ctx.get(row, "max_amount", parse_amount),
            "facility_limit": ctx.get(row, "facility_limit", parse_amount, required=False),
        }
        if not ctx.ok:
            continue
        try:
            offers.append(FinancingOffer(**values))
        except ValidationError as exc:
            ctx.fail(_validation_message(exc))
    sources = [o.source for o in offers]
    duplicates = sorted({s for s in sources if sources.count(s) > 1})
    if duplicates:
        errors.append(f"financing.csv: duplicate source(s): {', '.join(duplicates)}")
    if errors:
        raise IngestionError(errors)
    return offers


def parse_obligations_csv(text: str) -> list[Obligation]:
    """``date,category,amount``."""
    errors: list[str] = []
    rows = _rows(text, "obligations.csv", ("date", "category", "amount"), errors)
    out: list[Obligation] = []
    for number, row in enumerate(rows, start=1):
        ctx = _RowContext("obligations.csv", number, errors)
        when = ctx.get(row, "date", parse_iso_date)
        amount = ctx.get(row, "amount", parse_amount)
        category = row.get("category", "") or "Other"
        if not ctx.ok:
            continue
        try:
            out.append(Obligation(date=when, category=category, amount=amount))
        except ValidationError as exc:
            ctx.fail(_validation_message(exc))
    if errors:
        raise IngestionError(errors)
    return out


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error.get("loc", ()))
        parts.append(f"{location}: {error.get('msg')}")
    return "; ".join(parts)


def derive_buyer_history(rows: list[dict], as_of_date: date) -> dict[str, BuyerHistory]:
    """Per-buyer history from settled rows paid on or before ``as_of_date``.

    Each row needs ``buyer_id``, ``due_date`` and ``actual_payment_date`` (dates).
    delay = max(0, paid - due); late_rate = share with delay > 0; avg and std
    (population) are over late rows only (the conditional delay used by the
    synthetic timing model); std is 0 with fewer than 2 late rows.
    """
    delays: dict[str, list[int]] = {}
    for row in rows:
        paid = row.get("actual_payment_date")
        if paid is None or paid > as_of_date:
            continue
        delay = max(0, (paid - row["due_date"]).days)
        delays.setdefault(row["buyer_id"], []).append(delay)
    history: dict[str, BuyerHistory] = {}
    for buyer, values in delays.items():
        late = [d for d in values if d > 0]
        history[buyer] = BuyerHistory(
            late_rate=len(late) / len(values),
            avg_delay_days=statistics.fmean(late) if late else 0.0,
            std_delay_days=statistics.pstdev(late) if len(late) >= 2 else 0.0,
            invoice_count=len(values),
        )
    return history


def _pooled_history(rows: list[dict]) -> BuyerHistory | None:
    delays = [max(0, (r["actual_payment_date"] - r["due_date"]).days) for r in rows]
    if not delays:
        return None
    late = [d for d in delays if d > 0]
    return BuyerHistory(
        late_rate=len(late) / len(delays),
        avg_delay_days=statistics.fmean(late) if late else 0.0,
        std_delay_days=statistics.pstdev(late) if len(late) >= 2 else 0.0,
        invoice_count=0,
    )


_RECEIVABLE_REQUIRED = ("invoice_id", "buyer_id", "invoice_date", "due_date", "amount")


def parse_receivables_csv(text: str, as_of_date: date) -> tuple[list[Invoice], list[str]]:
    """Open invoices (with buyer history attached) and warnings.

    Columns: invoice_id, buyer_id, invoice_date, due_date, amount
    [, eligible_for_treds][, actual_payment_date]
    [, historical_avg_delay_days, historical_delay_std_days, historical_late_rate, history_invoice_count].
    """
    errors: list[str] = []
    warnings: list[str] = []
    rows = _rows(text, "receivables.csv", _RECEIVABLE_REQUIRED, errors)
    parsed: list[tuple[int, dict]] = []
    seen_ids: dict[str, int] = {}
    for number, row in enumerate(rows, start=1):
        ctx = _RowContext("receivables.csv", number, errors)
        record = {
            "invoice_id": row.get("invoice_id", ""),
            "buyer_id": row.get("buyer_id", ""),
            "invoice_date": ctx.get(row, "invoice_date", parse_iso_date),
            "due_date": ctx.get(row, "due_date", parse_iso_date),
            "amount": ctx.get(row, "amount", parse_amount),
            "eligible_for_treds": ctx.get(row, "eligible_for_treds", parse_bool, required=False, default=True),
            "actual_payment_date": ctx.get(row, "actual_payment_date", parse_iso_date, required=False),
            "historical_avg_delay_days": ctx.get(row, "historical_avg_delay_days", parse_finite_float, required=False),
            "historical_delay_std_days": ctx.get(row, "historical_delay_std_days", parse_finite_float, required=False),
            "historical_late_rate": ctx.get(row, "historical_late_rate", parse_fraction, required=False),
            "history_invoice_count": ctx.get(row, "history_invoice_count", int, required=False),
        }
        if not record["invoice_id"]:
            ctx.fail("invoice_id is required")
        if not record["buyer_id"]:
            ctx.fail("buyer_id is required")
        if record["invoice_id"] in seen_ids:
            ctx.fail(f"duplicate invoice_id '{record['invoice_id']}' (first seen in row {seen_ids[record['invoice_id']]})")
        elif record["invoice_id"]:
            seen_ids[record["invoice_id"]] = number
        if record["amount"] is not None and record["amount"] <= 0:
            ctx.fail(f"amount must be positive, got {row.get('amount')}")
        if (
            record["invoice_date"] is not None
            and record["due_date"] is not None
            and record["due_date"] < record["invoice_date"]
        ):
            ctx.fail("due_date is before invoice_date")
        if ctx.ok:
            parsed.append((number, record))
    if errors:
        raise IngestionError(errors)

    history_rows: list[dict] = []
    open_rows: list[tuple[int, dict]] = []
    for number, record in parsed:
        paid = record["actual_payment_date"]
        if paid is not None and paid <= as_of_date:
            history_rows.append(record)
            continue
        if record["invoice_date"] > as_of_date:
            warnings.append(
                f"receivables.csv row {number}: invoice_date after as_of_date; row skipped"
            )
            continue
        if paid is not None:
            warnings.append(
                f"receivables.csv row {number}: payment date after as_of_date ignored to prevent leakage"
            )
        open_rows.append((number, record))

    derived = derive_buyer_history(history_rows, as_of_date)
    pooled = _pooled_history(history_rows)
    if pooled is None and open_rows:
        warnings.append(
            "receivables.csv: no settled history rows; using default history "
            "(late rate 0.5, average delay 15 days, sd 10 days) with history_invoice_count 0"
        )

    invoices: list[Invoice] = []
    for number, record in open_rows:
        history = derived.get(record["buyer_id"])
        if history is None:
            history = pooled or DEFAULT_HISTORY
            if pooled is not None:
                history = BuyerHistory(pooled.late_rate, pooled.avg_delay_days, pooled.std_delay_days, 0)
        values = {
            "invoice_id": record["invoice_id"],
            "buyer_id": record["buyer_id"],
            "invoice_date": record["invoice_date"],
            "due_date": record["due_date"],
            "amount": record["amount"],
            "eligible_for_treds": record["eligible_for_treds"],
            "historical_late_rate": history.late_rate,
            "historical_avg_delay_days": history.avg_delay_days,
            "historical_delay_std_days": history.std_delay_days,
            "history_invoice_count": history.invoice_count,
        }
        for column in (
            "historical_avg_delay_days",
            "historical_delay_std_days",
            "historical_late_rate",
            "history_invoice_count",
        ):
            if record[column] is not None:
                values[column] = record[column]
        try:
            invoices.append(Invoice(**values))
        except ValidationError as exc:
            errors.append(f"receivables.csv row {number}: {_validation_message(exc)}")
    if errors:
        raise IngestionError(errors)
    return invoices, warnings


def load_case_from_csv_texts(
    receivables: str, obligations: str, financing: str, settings: str
) -> tuple[list[Invoice], list[Obligation], Scenario, list[str]]:
    """Parse all four inputs, aggregating errors across files."""
    errors: list[str] = []
    parsed_settings: dict | None = None
    offers: list[FinancingOffer] = []
    parsed_obligations: list[Obligation] = []
    try:
        parsed_settings = parse_settings_csv(settings)
    except IngestionError as exc:
        errors.extend(exc.errors)
    try:
        offers = parse_financing_csv(financing)
    except IngestionError as exc:
        errors.extend(exc.errors)
    try:
        parsed_obligations = parse_obligations_csv(obligations)
    except IngestionError as exc:
        errors.extend(exc.errors)
    invoices: list[Invoice] = []
    warnings: list[str] = []
    if parsed_settings is not None:
        try:
            invoices, warnings = parse_receivables_csv(receivables, parsed_settings["as_of_date"])  # type: ignore[arg-type]
        except IngestionError as exc:
            errors.extend(exc.errors)
    if errors:
        raise IngestionError(errors)
    assert parsed_settings is not None
    try:
        scenario = Scenario(financing_offers=offers, **parsed_settings)
    except ValidationError as exc:
        raise IngestionError([f"settings.csv: {_validation_message(exc)}"]) from exc
    if not invoices:
        warnings.append("receivables.csv: no open invoices as of as_of_date")
    as_of = scenario.as_of_date
    overdue = [o for o in parsed_obligations if o.date < as_of]
    if overdue:
        total = sum(o.amount for o in overdue)
        warnings.append(
            f"obligations.csv: {len(overdue)} obligation(s) dated before as_of_date "
            f"(total {total:,.0f}) are treated as overdue payables due on day 0"
        )
    beyond = [o for o in parsed_obligations if (o.date - as_of).days > scenario.horizon_days]
    if beyond:
        warnings.append(
            f"obligations.csv: {len(beyond)} obligation(s) fall after the horizon and are ignored"
        )
    return invoices, parsed_obligations, scenario, warnings


def _read(path: str | Path) -> str:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        return handle.read()


def load_case_from_files(
    receivables_path: str | Path,
    obligations_path: str | Path,
    financing_path: str | Path,
    settings_path: str | Path,
) -> tuple[list[Invoice], list[Obligation], Scenario, list[str]]:
    return load_case_from_csv_texts(
        _read(receivables_path), _read(obligations_path), _read(financing_path), _read(settings_path)
    )
