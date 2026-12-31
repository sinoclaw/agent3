from decimal import Decimal, ROUND_HALF_UP


def _q(v):
    return Decimal(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def line_total(qty, unit_price, tax_pct=0):
    if int(qty) <= 0:
        return {"subtotal": "0.00", "tax": "0.00", "total": "0.00"}
    subtotal = _q(Decimal(str(qty)) * Decimal(str(unit_price)))
    tax = _q(subtotal * Decimal(str(tax_pct)) / Decimal(100))
    total = subtotal + tax
    return {"subtotal": str(subtotal), "tax": str(tax), "total": str(total)}
