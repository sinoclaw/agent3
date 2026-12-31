"""Reporting helpers."""

from __future__ import annotations

from decimal import Decimal

from .calc import rate_decimal, round_money, total
from .models import Invoice


def _included(invoices: list[Invoice], year=None) -> list[Invoice]:
    out = []
    for invoice in invoices:
        if invoice.status == "void":
            continue
        if year is not None and str(invoice.issued)[:4] != str(year):
            continue
        out.append(invoice)
    return out


def monthly_summary(invoices: list[Invoice], rate="0.07", year=None) -> dict:
    buckets: dict[str, dict] = {}
    for invoice in _included(invoices, year):
        month = invoice.issued[:7]
        bucket = buckets.setdefault(month, {"count": 0, "total": Decimal("0")})
        bucket["count"] += 1
        bucket["total"] = bucket["total"] + total(invoice, rate)
    return {
        month: {
            "count": buckets[month]["count"],
            "total": str(round_money(buckets[month]["total"])),
        }
        for month in sorted(buckets)
    }


summary = monthly_summary


def customer_summary(invoices: list[Invoice], rate="0.07") -> dict:
    buckets: dict[str, dict] = {}
    for invoice in _included(invoices):
        bucket = buckets.setdefault(invoice.customer, {"count": 0, "total": Decimal("0")})
        bucket["count"] += 1
        bucket["total"] = bucket["total"] + total(invoice, rate)
    return {
        name: {"count": buckets[name]["count"], "total": str(round_money(buckets[name]["total"]))}
        for name in sorted(buckets)
    }


def top_customers(invoices: list[Invoice], rate="0.07", n: int = 3) -> list[tuple[str, Decimal]]:
    totals: dict[str, Decimal] = {}
    for invoice in _included(invoices):
        totals[invoice.customer] = totals.get(invoice.customer, Decimal("0")) + total(
            invoice, rate
        )
    ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return [(name, round_money(amount)) for name, amount in ranked[: max(int(n), 0)]]
