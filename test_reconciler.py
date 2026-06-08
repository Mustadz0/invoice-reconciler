#!/usr/bin/env python3
"""Tests for Invoice Reconciler."""
import sys
import tempfile
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.parser import parse_invoice, parse_bank_csv, extract_text
from core.matcher import fuzzy_match_invoice, run_reconciliation
from core.database import ReconDB
from core.models import Invoice, BankTransaction


def test_parse_invoice_txt():
    text = "INVOICE\n\nTest Vendor Inc\n123 Test St\n\nInvoice #: INV-001\nDate: 2026-01-15\nTotal: $1,250.00"
    inv = parse_invoice(text, "test.txt")
    assert inv.vendor_name == "Test Vendor Inc", f"got {inv.vendor_name!r}"
    assert inv.invoice_number == "INV-001", f"got {inv.invoice_number!r}"
    assert inv.date == "2026-01-15", f"got {inv.date!r}"
    assert inv.total_amount == Decimal("1250.00"), f"got {inv.total_amount}"
    assert inv.parser_confidence > 0.5


def test_parse_bank_csv():
    csv_text = "Date,Description,Amount\n2026-01-15,Payment Received,1250.00\n"
    txs = parse_bank_csv(csv_text)
    assert len(txs) == 1
    assert txs[0].amount == Decimal("1250.00")
    assert txs[0].description == "Payment Received"


def test_fuzzy_match():
    inv = Invoice(id=1, vendor_name="Test Vendor Inc", invoice_number="INV-001",
                  date="2026-01-15", total_amount=Decimal("1250.00"))
    txs = [
        BankTransaction(id=1, date="2026-01-15", description="Test Vendor Inc - INV-001", amount=Decimal("1250.00")),
        BankTransaction(id=2, date="2026-02-01", description="Other Vendor", amount=Decimal("500.00")),
    ]
    results = fuzzy_match_invoice(inv, txs)
    assert len(results) > 0
    best = results[0]
    assert best.status == "matched"
    assert best.confidence >= 0.7


def test_database():
    db = ReconDB()
    inv = Invoice(vendor_name="DB Test", invoice_number="DB-001",
                  total_amount=Decimal("100.00"))
    inv_id = db.add_invoice(inv)
    assert inv_id > 0

    rows = db.get_invoices()
    assert any(r["id"] == inv_id for r in rows)

    db.delete_invoice(inv_id)
    rows = db.get_invoices()
    assert not any(r["id"] == inv_id for r in rows)
    db.close()


def test_reconciliation():
    invoices = [
        {"id": 1, "vendor_name": "Test Co", "invoice_number": "T001", "date": "2026-01-15", "total_amount": 500.00},
        {"id": 2, "vendor_name": "Other Co", "invoice_number": "T002", "date": "2026-01-20", "total_amount": 999.99},
    ]
    bank = [
        {"id": 1, "date": "2026-01-15", "description": "Test Co - T001", "amount": -500.00, "currency": "USD", "reference": ""},
        {"id": 2, "date": "2026-02-01", "description": "Random", "amount": -200.00, "currency": "USD", "reference": ""},
    ]
    result = run_reconciliation(invoices, bank)
    assert result["summary"]["total_invoices"] == 2
    assert result["summary"]["matched"] >= 1


def test_parse_extract_text_txt():
    import os
    p = Path(tempfile.mktemp(suffix=".txt"))
    p.write_text("INVOICE\nVendor: Test\nTotal: $100.00", encoding="utf-8")
    text = extract_text(p)
    assert "Vendor" in text
    p.unlink(missing_ok=True)


if __name__ == "__main__":
    test_parse_invoice_txt()
    print("  [OK] test_parse_invoice_txt")
    test_parse_bank_csv()
    print("  [OK] test_parse_bank_csv")
    test_fuzzy_match()
    print("  [OK] test_fuzzy_match")
    test_database()
    print("  [OK] test_database")
    test_reconciliation()
    print("  [OK] test_reconciliation")
    test_parse_extract_text_txt()
    print("  [OK] test_parse_extract_text_txt")
    print("\n  All tests passed!")
