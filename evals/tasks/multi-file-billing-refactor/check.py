import sys, json, importlib.util
from pathlib import Path
ws = Path(sys.argv[1])
res = []
sys.path.insert(0, str(ws))
try:
    from app.pricing import line_total
    from app.invoice import build, to_json
    res.append(line_total(2, "12.50", 8) == {"subtotal": "25.00", "tax": "2.00", "total": "27.00"})
    res.append(line_total(3, "0.335", 5) == {"subtotal": "1.01", "tax": "0.05", "total": "1.06"})
    res.append(line_total(0, "9.99", 10) == {"subtotal": "0.00", "tax": "0.00", "total": "0.00"})
    inv = build([{"sku": "A", "qty": 2, "unit_price": "12.50"}, {"sku": "B", "qty": -1, "unit_price": "5.00"}, {"sku": "C", "qty": 1, "unit_price": "0.335"}], tax_pct=8)
    ok_inv = inv == {"lines": [
        {"sku": "A", "subtotal": "25.00", "tax": "2.00", "total": "27.00"},
        {"sku": "C", "subtotal": "0.34", "tax": "0.03", "total": "0.37"},
    ], "total": "27.37"}
    res.append(ok_inv)
    res.append(to_json(inv) == json.dumps(inv, sort_keys=True, separators=(",", ":")))
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 5, "all_pass": len(res)==5 and all(res)}))
