def line_total(qty, unit_price, tax_pct=0):
    if qty <= 0:
        return {"subtotal": "0.00", "tax": "0.00", "total": "0.00"}
    subtotal = qty * unit_price
    tax = subtotal * tax_pct / 100
    return {"subtotal": f"{subtotal:.2f}", "tax": f"{tax:.2f}", "total": f"{subtotal + tax:.2f}"}
