# Pricing + invoice modules

`app/pricing.py` — `line_total(qty, unit_price, tax_pct=0)`:
- Uses Decimal(str(...)); subtotal = qty * unit_price rounded HALF_UP to 2 decimals.
- tax = subtotal * tax_pct / 100 rounded HALF_UP to 2 decimals.
- Returns {"subtotal": "x.xx", "tax": "x.xx", "total": "x.xx"} (total = subtotal + tax, strings with 2 decimals).
- qty <= 0 returns all zero amounts.

`app/invoice.py` — `build(items, tax_pct=5)` and `to_json(inv)`:
- `items` is a list of {"sku": str, "qty": int, "unit_price": str|number}.
- Skip items with qty <= 0.
- Each output line: {"sku": ..., "subtotal": ..., "tax": ..., "total": ...} from line_total(qty, unit_price, tax_pct).
- Invoice: {"lines": [...], "total": "sum of line totals, 2 decimals"}.
- `to_json(inv)` returns JSON with sorted keys and compact separators `(",", ":")`.
