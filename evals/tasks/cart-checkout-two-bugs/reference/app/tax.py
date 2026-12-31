from decimal import Decimal, ROUND_HALF_UP


def round_money(value):
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def tax_for(amount, pct):
    return round_money(Decimal(str(amount)) * Decimal(str(pct)) / Decimal(100))
