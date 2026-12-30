# apply_discount(prices, pct)
- Returns a list of prices with `pct` percent discount applied: price * (100 - pct) / 100.
- Each result rounded to 2 decimals, HALF_UP (9.045 -> 9.05; 18.135 -> 18.14).
- `pct` may be 0 (returns the original values) and up to 100.
- Must use exact decimal arithmetic (no float rounding error). Returns numbers (int/float or Decimal), not strings.
