import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
res = []
sys.path.insert(0, str(ws))
try:
    from app.cart import checkout, line_totals
    from app.tax import round_money, tax_for
    res.append(str(round_money("1.005")) == "1.01" and str(tax_for("10.00", 5)) == "0.50")
    res.append([str(x) for x in line_totals([{"qty": 1, "price": "1.005"}, {"qty": 0, "price": "9.99"}, {"qty": -2, "price": "1.00"}])] == ["1.01"])
    a = checkout([{"qty": 4, "price": "25.00"}], 10, free_shipping_threshold="100.00")
    res.append(a == {"subtotal": "100.00", "shipping": "0.00", "tax": "10.00", "total": "110.00"})
    b = checkout([{"qty": 2, "price": "12.50"}, {"qty": 1, "price": "0.99"}], 8)
    res.append(b == {"subtotal": "25.99", "shipping": "7.99", "tax": "2.08", "total": "36.06"})
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 4, "all_pass": len(res)==4 and all(res)}))
