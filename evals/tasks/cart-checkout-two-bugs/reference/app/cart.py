from decimal import Decimal

from .tax import round_money, tax_for


def line_totals(items):
    out = []
    for it in items:
        if int(it.get("qty") or 0) <= 0:
            continue
        out.append(round_money(Decimal(str(it["qty"])) * Decimal(str(it["price"]))))
    return out


def checkout(items, tax_pct, free_shipping_threshold="100.00", shipping_fee="7.99"):
    subtotal = sum(line_totals(items), Decimal("0.00"))
    threshold = Decimal(str(free_shipping_threshold))
    fee = Decimal(str(shipping_fee))
    shipping = Decimal("0.00") if subtotal >= threshold else fee
    tax = tax_for(subtotal, tax_pct)
    total = subtotal + shipping + tax
    return {
        "subtotal": str(round_money(subtotal)),
        "shipping": str(round_money(shipping)),
        "tax": str(round_money(tax)),
        "total": str(round_money(total)),
    }
