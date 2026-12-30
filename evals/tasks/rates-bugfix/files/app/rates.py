def apply_discount(prices, pct):
    """Return prices with pct% discount applied, each rounded to 2 decimal places."""
    return [round(p * (1 - pct / 100), 2) for p in prices]
