from decimal import Decimal, ROUND_HALF_UP

from .textutil import normalize_key


def summarize(entries):
    sums = {}
    for e in entries:
        if str(e.get("status") or "") != "ok":
            continue
        k = normalize_key(e.get("vendor", ""))
        sums[k] = sums.get(k, Decimal("0")) + Decimal(str(e.get("amount", "0")))
    out = {}
    for k in sorted(sums):
        out[k] = str(sums[k].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return out
