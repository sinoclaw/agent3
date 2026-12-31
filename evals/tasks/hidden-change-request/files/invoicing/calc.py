"""Money calculations."""

from __future__ import annotations

from decimal import Decimal

from .models import Invoice


def subtotal(invoice: Invoice) -> Decimal:
    total = Decimal("0")
    for line in invoice.lines:
        total += Decimal(line.qty) * Decimal(line.unit_price)
    return total


def tax_amount(invoice: Invoice, rate) -> Decimal:
    return round(subtotal(invoice) * Decimal(str(rate)), 2)


def total(invoice: Invoice, rate) -> Decimal:
    return round(subtotal(invoice) * (Decimal("1") + Decimal(str(rate))), 2)
