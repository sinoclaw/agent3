from decimal import Decimal, ROUND_HALF_UP


def apply_discount(prices, pct):
    """Return prices with pct% discount applied, each rounded to 2 decimal places (HALF_UP)."""
    factor = (Decimal(100) - Decimal(str(pct))) / Decimal(100)
    out = []
    for p in prices:
        out.append((Decimal(str(p)) * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return out
