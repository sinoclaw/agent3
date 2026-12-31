import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"R-1": "10.00", "R-2": "6.00", "R-3": "7.00", "R-5": "2.50", "R-6": "4.00", "R-7": "0.10"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and got == want
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
