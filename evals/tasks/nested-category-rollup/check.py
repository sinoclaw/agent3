import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"Electronics": "1159.00", "Books": "62.88", "Frozen": "0.00"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and list(got.items()) == list(want.items())
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
