import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"remaining": {"INV-1": "5.00", "INV-2": "0.00", "INV-3": "30.00", "INV-4": "0.00"}, "total_remaining": "35.00"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and got.get("remaining") == want["remaining"] and got.get("total_remaining") == want["total_remaining"]
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
