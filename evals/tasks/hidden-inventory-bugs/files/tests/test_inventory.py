"""Visible smoke tests for inventory.py (they pass; SPEC.md is the contract)."""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inventory import apply_movements, expiring_by, stock_value


def _lot(lid, sku, qty, expiry=None):
    return {"id": lid, "sku": sku, "qty": qty, "expiry": expiry}


def test_receipt_creates_lot():
    lots, applied = apply_movements([], [{"id": "m1", "sku": "A", "qty": 5, "date": "2027-02-01", "expiry": "2027-06-01"}])
    assert [lot["qty"] for lot in lots] == [5]
    assert lots[0]["id"] == "m1"
    assert applied == {"m1"}


def test_issue_consumes_earliest_expiry_first():
    lots = [_lot("L2", "A", 4, "2027-05-01"), _lot("L1", "A", 3, "2027-03-01")]
    out, _ = apply_movements(lots, [{"id": "m2", "sku": "A", "qty": -5, "date": "2027-02-01", "expiry": None}])
    by_id = {lot["id"]: lot["qty"] for lot in out}
    assert by_id == {"L1": 0, "L2": 2} or by_id == {"L2": 2}


def test_stock_value_simple():
    lots = [_lot("L1", "A", 3), _lot("L2", "B", 2)]
    assert stock_value(lots, {"A": "2.50", "B": "10.00"}) == Decimal("27.50")


def test_expiring_by_basic():
    lots = [_lot("L1", "A", 1, "2027-01-01"), _lot("L2", "A", 1, "2027-03-01")]
    assert expiring_by(lots, "2027-02-01") == ["L1"]
