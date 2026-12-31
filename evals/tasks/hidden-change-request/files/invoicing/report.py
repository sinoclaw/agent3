"""Reporting helpers."""

from __future__ import annotations

from .calc import total
from .models import Invoice


def monthly_summary(invoices: list[Invoice], rate="0.07") -> dict:
    out: dict = {}
    for invoice in invoices:
        month = invoice.issued[:7]
        bucket = out.setdefault(month, {"count": 0, "total": 0.0})
        bucket["count"] += 1
        bucket["total"] += float(total(invoice, rate))
    return out
