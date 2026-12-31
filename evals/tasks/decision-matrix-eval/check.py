import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = ["auto_approve", "manual_review", "reject", "instant", "auto_approve", "reject", "reject", "auto_approve"]
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
if isinstance(got, list):
    norm = []
    for item in got:
        if isinstance(item, dict):
            norm.append(str(item.get("decision") or ""))
        else:
            norm.append(str(item))
    ok = norm == want and (not got or not isinstance(got[0], dict) or [x.get("id") for x in got] == list(range(1, len(want)+1)))
else:
    ok = False
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
