from decimal import Decimal, ROUND_HALF_UP


def _dec(v):
    if v is None or v == "":
        return Decimal("0")
    return Decimal(str(v))


def summarize(rows):
    units = 0
    revenue = Decimal("0")
    for r in rows:
        if r.get("status") != "sold":
            continue
        qty = _dec(r.get("qty"))
        price = _dec(r.get("price"))
        units += int(qty)
        revenue += qty * price
    revenue = revenue.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"units": units, "revenue": str(revenue)}
