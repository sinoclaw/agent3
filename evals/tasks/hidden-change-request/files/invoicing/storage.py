"""Loading invoices from JSON."""

from __future__ import annotations

import json
from pathlib import Path

from .models import Invoice, LineItem


def load_invoices(path) -> list[Invoice]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("invoices", [])
    out: list[Invoice] = []
    for raw in data:
        lines = [
            LineItem(
                item=line["item"],
                qty=line["qty"],
                unit_price=line["unit_price"],
            )
            for line in raw.get("lines", [])
        ]
        out.append(
            Invoice(
                id=raw["id"],
                customer=raw["customer"],
                issued=raw["issued"],
                lines=lines,
                currency=raw.get("currency", "CNY"),
                status=raw.get("status", "open"),
            )
        )
    return out
