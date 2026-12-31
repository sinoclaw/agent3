import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"C1": "45.44", "C2": "100.00", "C3": "0.50"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and got == want
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
