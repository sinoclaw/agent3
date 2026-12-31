import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = ["auto_approve", "manual_review", "reject", "instant", "auto_approve", "reject", "reject", "auto_approve"]
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, list) and got == want
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
