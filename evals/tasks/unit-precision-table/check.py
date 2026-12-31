import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"weight": "1701.750", "length": "4000.310", "volume": "2250.000"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and all(str(got.get(k)) == v for k, v in want.items())
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
