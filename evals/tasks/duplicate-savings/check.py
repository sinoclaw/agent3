import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"savings_bytes": 450, "duplicate_groups": 2, "largest_group": 3}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and all(got.get(k) == v for k, v in want.items())
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
