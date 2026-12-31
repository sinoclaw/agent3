from .tax import round_money, tax_for


def line_totals(items):
    return [round_money(it["qty"] * it["price"]) for it in items]


def checkout(items, tax_pct, free_shipping_threshold="100.00", shipping_fee="7.99"):
    lines = line_totals(items)
    subtotal = sum(lines)
    shipping = 0 if subtotal > float(free_shipping_threshold) else float(shipping_fee)
    tax = tax_for(subtotal + shipping, tax_pct)
    total = subtotal + shipping + tax
    return {
        "subtotal": f"{subtotal:.2f}",
        "shipping": f"{shipping:.2f}",
        "tax": f"{tax:.2f}",
        "total": f"{total:.2f}",
    }
