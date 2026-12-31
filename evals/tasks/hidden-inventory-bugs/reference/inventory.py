"""Batch inventory — see SPEC.md."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any


class InsufficientStock(Exception):
    """Raised when an issue movement asks for more than is consumable."""


def _day(value: str) -> date:
    return date.fromisoformat(value)


def _fefo_key(lot: dict[str, Any]) -> tuple[bool, str, str]:
    expiry = lot.get("expiry")
    return (expiry is None, expiry or "", str(lot["id"]))


def apply_movements(
    lots: list[dict[str, Any]],
    movements: list[dict[str, Any]],
    applied_ids: Any = (),
) -> tuple[list[dict[str, Any]], set[str]]:
    """Apply ``movements`` in order; return ``(lots, applied_ids)``."""
    current = [dict(lot) for lot in lots]
    applied = set(applied_ids)
    for movement in movements:
        mid = str(movement["id"])
        if mid in applied:
            continue
        qty = int(movement["qty"])
        if qty == 0:
            raise ValueError("movement qty must be non-zero")
        if qty > 0:
            current.append(
                {
                    "id": mid,
                    "sku": movement["sku"],
                    "qty": qty,
                    "expiry": movement.get("expiry"),
                }
            )
            applied.add(mid)
            continue
        need = -qty
        today = _day(movement["date"])
        candidates = [
            lot
            for lot in current
            if lot["sku"] == movement["sku"]
            and lot["qty"] > 0
            and (lot.get("expiry") is None or _day(lot["expiry"]) >= today)
        ]
        candidates.sort(key=_fefo_key)
        available = sum(int(lot["qty"]) for lot in candidates)
        if available < need:
            raise InsufficientStock(
                f"sku {movement['sku']}: need {need}, consumable {available}"
            )
        for lot in candidates:
            if need == 0:
                break
            take = min(int(lot["qty"]), need)
            lot["qty"] = int(lot["qty"]) - take
            need -= take
        current = [lot for lot in current if int(lot["qty"]) > 0]
        applied.add(mid)
    return current, applied


def stock_value(lots: list[dict[str, Any]], prices: dict[str, Any]) -> Decimal:
    """Total value of ``lots`` in ``prices`` currency, half-up to 2 decimals."""
    total = Decimal(0)
    for lot in lots:
        total += Decimal(int(lot["qty"])) * Decimal(str(prices[lot["sku"]]))
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def expiring_by(lots: list[dict[str, Any]], day: str) -> list[str]:
    """Ids of lots expiring on or before ``day``, sorted by (expiry, id)."""
    limit = _day(day)
    hits = [
        lot
        for lot in lots
        if lot.get("expiry") is not None and _day(lot["expiry"]) <= limit
    ]
    hits.sort(key=lambda lot: (lot["expiry"], str(lot["id"])))
    return [str(lot["id"]) for lot in hits]
