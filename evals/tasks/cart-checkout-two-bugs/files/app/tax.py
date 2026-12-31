def round_money(value):
    return round(float(value), 2)


def tax_for(amount, pct):
    return round(amount * pct / 100, 2)
