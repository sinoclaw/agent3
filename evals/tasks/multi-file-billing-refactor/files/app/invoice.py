import json
from .pricing import line_total


def build(items, tax_pct=5):
    lines = []
    for it in items:
        t = line_total(it["qty"], it["unit_price"], tax_pct)
        lines.append({"sku": it["sku"], **t})
    total = sum(float(l["total"]) for l in lines)
    return {"lines": lines, "total": f"{total:.2f}"}


def to_json(inv):
    return json.dumps(inv, sort_keys=True)
