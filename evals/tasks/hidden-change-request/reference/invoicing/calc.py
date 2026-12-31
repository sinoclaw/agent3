"""Money calculations."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .models import Invoice

TWO_PLACES = Decimal("0.01")


def round_money(value) -> Decimal:
    """Quantize a money amount to 2 decimals, rounding half-up."""
    return Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def rate_decimal(rate) -> Decimal:
    """Coerce ``rate`` (number or "7%" string) to a non-negative Decimal."""
    text = str(rate).strip()
    try:
        if text.endswith("%"):
            value = Decimal(text[:-1].strip()) / Decimal(100)
        else:
            value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid rate {rate!r}") from exc
    if value < 0:
        raise ValueError("rate must be >= 0")
    return value


def subtotal(invoice: Invoice) -> Decimal:
    total = Decimal("0")
    for line in invoice.lines:
        total += line.net()
    return total


def tax_amount(invoice: Invoice, rate) -> Decimal:
    return round_money(subtotal(invoice) * rate_decimal(rate))


def total(invoice: Invoice, rate) -> Decimal:
    return round_money(subtotal(invoice) + tax_amount(invoice, rate))


def credit_note(invoice: Invoice, rate) -> dict:
    return {
        "invoice_id": invoice.id,
        "customer": invoice.customer,
        "total": str(round_money(-total(invoice, rate))),
    }
