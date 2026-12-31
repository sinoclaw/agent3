import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = json.loads("{\"vendor_name\": \"Northwind Services Ltd\", \"unit_price\": \"41.00\", \"setup_fee\": \"0.00\", \"warranty_months\": \"18\", \"payment_days\": \"30\", \"penalty_pct\": \"1.5\", \"annual_total\": \"59655.00\"}")
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
keys = list(want.keys())
res = [isinstance(got, dict) and str(got.get(k)) == str(want[k]) for k in keys]
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": len(res), "all_pass": all(res)}))
