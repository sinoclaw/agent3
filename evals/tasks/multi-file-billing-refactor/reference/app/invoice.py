import json
from decimal import Decimal

from .pricing import line_total


def build(items, tax_pct=5):
    lines = []
    total = Decimal("0.00")
    for it in items:
        qty = int(it.get("qty") or 0)
        if qty <= 0:
            continue
        t = line_total(qty, it["unit_price"], tax_pct)
        lines.append({"sku": it["sku"], **t})
        total += Decimal(t["total"])
    return {"lines": lines, "total": str(total.quantize(Decimal("0.01")))}


def to_json(inv):
    return json.dumps(inv, sort_keys=True, separators=(",", ":"))
