"""CSV ingestion tests (WP7)."""

from datetime import date
from pathlib import Path
import statistics

import pytest

from decision_lab.ingest import (
    IngestionError,
    derive_buyer_history,
    load_case_from_csv_texts,
    load_case_from_files,
    parse_amount,
    parse_receivables_csv,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
AS_OF = date(2026, 10, 1)


def example_texts() -> dict[str, str]:
    return {
        name: (EXAMPLES / f"{name}.csv").read_text(encoding="utf-8-sig")
        for name in ("receivables", "obligations", "financing", "settings")
    }


def test_example_files_load():
    invoices, obligations, scenario, warnings = load_case_from_files(
        EXAMPLES / "receivables.csv",
        EXAMPLES / "obligations.csv",
        EXAMPLES / "financing.csv",
        EXAMPLES / "settings.csv",
    )
    assert scenario.as_of_date == AS_OF
    assert len(invoices) >= 10
    assert len(obligations) >= 13
    ids = {i.invoice_id for i in invoices}
    assert not any(i.startswith("H-") for i in ids)  # settled history rows are not open invoices
    assert any(not i.eligible_for_treds for i in invoices)
    assert any(i.due_date < AS_OF for i in invoices)  # one overdue invoice
    no_history = [i for i in invoices if i.buyer_id == "BUYER-F"]
    assert no_history and all(i.history_invoice_count == 0 for i in no_history)
    od = next(o for o in scenario.financing_offers if o.source == "OD")
    assert od.facility_limit == 2_000_000
    assert any("leakage" in w for w in warnings)


def test_derived_history_matches_hand_calculation_for_buyer_b():
    invoices, _, _, _ = load_case_from_files(
        EXAMPLES / "receivables.csv",
        EXAMPLES / "obligations.csv",
        EXAMPLES / "financing.csv",
        EXAMPLES / "settings.csv",
    )
    b = next(i for i in invoices if i.buyer_id == "BUYER-B")
    # BUYER-B settled delays: 0, 10, 20, 30, 0 days.
    assert b.history_invoice_count == 5
    assert b.historical_late_rate == pytest.approx(3 / 5)
    assert b.historical_avg_delay_days == pytest.approx(20.0)
    assert b.historical_delay_std_days == pytest.approx(statistics.pstdev([10, 20, 30]))


def test_derive_buyer_history_direct():
    rows = [
        {"buyer_id": "X", "due_date": date(2026, 9, 1), "actual_payment_date": date(2026, 9, 1)},
        {"buyer_id": "X", "due_date": date(2026, 9, 1), "actual_payment_date": date(2026, 9, 11)},
        {"buyer_id": "X", "due_date": date(2026, 9, 1), "actual_payment_date": date(2026, 10, 9)},  # after as_of
    ]
    history = derive_buyer_history(rows, AS_OF)["X"]
    assert history.invoice_count == 2
    assert history.late_rate == 0.5
    assert history.avg_delay_days == 10
    assert history.std_delay_days == 0


def test_payment_after_as_of_is_excluded_from_history_and_invoice_stays_open():
    text = (
        "invoice_id,buyer_id,invoice_date,due_date,amount,actual_payment_date\n"
        "H1,B,2026-07-01,2026-08-01,100000,2026-08-11\n"
        "H2,B,2026-07-01,2026-08-15,100000,2026-08-15\n"
        "LEAK,B,2026-08-20,2026-09-25,200000,2026-10-20\n"
        "OPEN,B,2026-09-01,2026-10-30,300000,\n"
    )
    invoices, warnings = parse_receivables_csv(text, AS_OF)
    assert [i.invoice_id for i in invoices] == ["LEAK", "OPEN"]
    leak = invoices[0]
    # Only H1 (10 days late) and H2 (on time) count; LEAK's 25-day delay is not used.
    assert leak.history_invoice_count == 2
    assert leak.historical_late_rate == 0.5
    assert leak.historical_avg_delay_days == 10
    assert any("row 3" in w and "leakage" in w for w in warnings)


def test_future_invoice_rows_are_skipped_with_warning():
    text = (
        "invoice_id,buyer_id,invoice_date,due_date,amount\n"
        "NOW,B,2026-09-01,2026-10-30,300000\n"
        "LATER,B,2026-10-05,2026-11-30,300000\n"
    )
    invoices, warnings = parse_receivables_csv(text, AS_OF)
    assert [i.invoice_id for i in invoices] == ["NOW"]
    assert any("row 2" in w and "skipped" in w for w in warnings)
    assert any("default history" in w for w in warnings)
    assert invoices[0].historical_late_rate == 0.5 and invoices[0].history_invoice_count == 0


def test_explicit_history_columns_override_derived_values():
    text = (
        "invoice_id,buyer_id,invoice_date,due_date,amount,actual_payment_date,historical_late_rate,history_invoice_count\n"
        "H1,B,2026-07-01,2026-08-01,100000,2026-08-11,,\n"
        "OPEN,B,2026-09-01,2026-10-30,300000,,0.9,40\n"
    )
    (invoice,), _ = parse_receivables_csv(text, AS_OF)
    assert invoice.historical_late_rate == 0.9
    assert invoice.history_invoice_count == 40
    assert invoice.historical_avg_delay_days == 10  # derived, not overridden


def test_errors_are_aggregated_with_row_numbers():
    text = (
        "invoice_id,buyer_id,invoice_date,due_date,amount,eligible_for_treds\n"
        "OK,B,2026-09-01,2026-10-30,300000,yes\n"
        "BAD1,B,2026-09-01,31/12/2026,300000,yes\n"
        "BAD2,B,2026-09-10,2026-09-01,abc,maybe\n"
    )
    with pytest.raises(IngestionError) as info:
        parse_receivables_csv(text, AS_OF)
    errors = info.value.errors
    assert any(e.startswith("receivables.csv row 2: due_date '31/12/2026' is not ISO YYYY-MM-DD") for e in errors)
    assert any(e.startswith("receivables.csv row 3: amount 'abc'") for e in errors)
    assert any(e.startswith("receivables.csv row 3: eligible_for_treds 'maybe'") for e in errors)
    assert len(errors) >= 3


def test_missing_required_columns_and_cross_file_aggregation():
    texts = example_texts()
    texts["receivables"] = "invoice_id,buyer_id,amount\nX,B,100\n"
    texts["settings"] = "key,value\nopening_cash,100\n"
    with pytest.raises(IngestionError) as info:
        load_case_from_csv_texts(texts["receivables"], texts["obligations"], texts["financing"], texts["settings"])
    joined = " | ".join(info.value.errors)
    assert "settings.csv: missing required setting 'as_of_date'" in joined
    assert "settings.csv: missing required setting 'minimum_cash_buffer'" in joined


def test_bom_prefixed_csv_parses():
    texts = example_texts()
    bom = {name: "﻿" + text for name, text in texts.items()}
    invoices, obligations, scenario, _ = load_case_from_csv_texts(
        bom["receivables"], bom["obligations"], bom["financing"], bom["settings"]
    )
    plain = load_case_from_csv_texts(texts["receivables"], texts["obligations"], texts["financing"], texts["settings"])
    assert invoices == plain[0] and obligations == plain[1] and scenario == plain[2]


def test_bom_file_on_disk(tmp_path):
    texts = example_texts()
    paths = {}
    for name, text in texts.items():
        path = tmp_path / f"{name}.csv"
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        paths[name] = path
    invoices, _, _, _ = load_case_from_files(paths["receivables"], paths["obligations"], paths["financing"], paths["settings"])
    assert invoices


def test_indian_grouped_amount():
    assert parse_amount("1,00,000") == 100000
    assert parse_amount("₹ 2,50,000.50") == 250000.5
    assert parse_amount("INR 5,000") == 5000
