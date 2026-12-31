import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"gold": "225.72", "silver": "76.00", "none": "43.48"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
res = [isinstance(got, dict) and set(got.keys()) == set(want.keys()) and all(str(got.get(k)) == v for k, v in want.items())]
print(json.dumps({"n_passed": int(res[0]), "n_criteria": 1, "all_pass": bool(res[0])}))
