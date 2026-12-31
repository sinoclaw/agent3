import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"transaction": "T-101", "debit": "500.00", "credit": "490.00", "difference": "10.00"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and all(str(got.get(k)) == v for k, v in want.items())
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
