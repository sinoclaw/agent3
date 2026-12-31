import sys, importlib.util, json
from pathlib import Path
ws = Path(sys.argv[1])
res = []
try:
    spec = importlib.util.spec_from_file_location("summarize", str(ws / "app" / "summarize.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    f = mod.summarize
    rows = [
        {"sku": "A", "status": "sold", "qty": "2", "price": "0.1"},
        {"sku": "A", "status": "refunded", "qty": "5", "price": "9.99"},
        {"sku": "B", "status": "sold", "qty": -1, "price": "3.05"},
        {"sku": "C", "status": "sold", "qty": None, "price": "1.00"},
        {"sku": "D", "status": "sold", "qty": 3, "price": None},
        {"sku": "E", "status": "sold", "qty": "1", "price": "10.005"},
    ]
    snap = [dict(r) for r in rows]
    got = f(rows)
    res.append(got.get("units") == 5)
    res.append(got.get("revenue") == "7.16")
    res.append(f([]) == {"units": 0, "revenue": "0.00"})
    res.append(rows == snap)
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 4, "all_pass": len(res)==4 and all(res)}))
