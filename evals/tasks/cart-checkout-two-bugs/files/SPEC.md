# cart / tax
`app/tax.py`:
- `round_money(value)`: Decimal(str(value)) rounded HALF_UP to 2 decimals, returns Decimal.
- `tax_for(amount, pct)`: round_money(amount * pct / 100), returns Decimal.
`app/cart.py`:
- `line_totals(items)`: for each {"qty": int, "price": str|number} with qty > 0: line = round_money(qty * price). Skip qty <= 0.
- `checkout(items, tax_pct, free_shipping_threshold="100.00", shipping_fee="7.99")`: 
  subtotal = sum(line_totals) (Decimal, already rounded per line), shipping = 0 if subtotal >= threshold else fee, tax = tax_for(subtotal, tax_pct) (tax on subtotal only, NOT shipping), total = subtotal + shipping + tax.
  Return {"subtotal": "x.xx", "shipping": "x.xx", "tax": "x.xx", "total": "x.xx"} strings.
