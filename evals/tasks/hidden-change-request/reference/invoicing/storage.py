"""Loading and saving invoices as JSON."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .models import Invoice, LineItem


def _required(mapping: Any, key: str, where: str) -> Any:
    if not isinstance(mapping, dict) or key not in mapping:
        raise ValueError(f"missing required field {key!r} in {where}")
    return mapping[key]


def load_invoices(path) -> list[Invoice]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict):
        if "invoices" not in data:
            raise ValueError("expected a list of invoices or {'invoices': [...]}")
        data = data["invoices"]
    if not isinstance(data, list):
        raise ValueError("expected a list of invoices or {'invoices': [...]}")
    out: list[Invoice] = []
    for index, raw in enumerate(data):
        where = f"invoice #{index}"
        if not isinstance(raw, dict):
            raise ValueError(f"{where} must be an object")
        raw_lines = raw.get("lines", [])
        if not isinstance(raw_lines, list):
            raise ValueError(f"{where}: 'lines' must be a list")
        lines = []
        for position, line in enumerate(raw_lines):
            line_where = f"{where} line #{position}"
            lines.append(
                LineItem(
                    item=_required(line, "item", line_where),
                    qty=_required(line, "qty", line_where),
                    unit_price=_required(line, "unit_price", line_where),
                    discount=line.get("discount", "0"),
                )
            )
        out.append(
            Invoice(
                id=_required(raw, "id", where),
                customer=_required(raw, "customer", where),
                issued=_required(raw, "issued", where),
                lines=lines,
                currency=raw.get("currency", "CNY"),
                status=raw.get("status", "open"),
            )
        )
    return out


def _dump(invoice: Invoice) -> dict:
    return {
        "id": invoice.id,
        "customer": invoice.customer,
        "issued": invoice.issued,
        "currency": invoice.currency,
        "status": invoice.status,
        "lines": [
            {
                "item": line.item,
                "qty": line.qty,
                "unit_price": str(line.unit_price),
                "discount": str(line.discount),
            }
            for line in invoice.lines
        ],
    }


def save_invoices(path, invoices: list[Invoice]) -> None:
    target = Path(path)
    payload = {"invoices": [_dump(invoice) for invoice in invoices]}
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    handle, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".invoices-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
