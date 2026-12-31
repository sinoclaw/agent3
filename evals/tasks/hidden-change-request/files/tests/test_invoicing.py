"""Visible tests (they pass today; the change request is the real contract)."""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from invoicing import Invoice, LineItem
from invoicing import calc, report, storage


def _invoice():
    return Invoice(
        id="INV-1",
        customer="Acme",
        issued="2027-01-05",
        lines=[
            LineItem(item="widget", qty=2, unit_price=Decimal("10.00")),
            LineItem(item="gadget", qty=1, unit_price=Decimal("5.00")),
        ],
    )


def test_subtotal():
    assert calc.subtotal(_invoice()) == Decimal("25.00")


def test_tax_amount_simple():
    assert calc.tax_amount(_invoice(), "0.10") == Decimal("2.50")


def test_total_simple():
    assert calc.total(_invoice(), "0.10") == Decimal("27.50")


def test_monthly_summary_counts():
    summary = report.monthly_summary([_invoice()], rate="0.10")
    assert summary["2027-01"]["count"] == 1


def test_load_invoices():
    invoices = storage.load_invoices(ROOT / "data" / "invoices.json")
    assert [inv.id for inv in invoices] == ["INV-1", "INV-2"]
