import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = json.loads("{\"total_minutes\": 860, \"tickets\": {\"T1\": 90, \"T2\": 360, \"T3\": 0, \"T4\": 75, \"T5\": 60, \"T6\": 0, \"T7\": 15, \"T8\": 260}}")
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok1 = isinstance(got, dict) and str(got.get("total_minutes")) == str(want["total_minutes"])
ok2 = isinstance(got, dict) and isinstance(got.get("tickets"), dict) and all(str(got["tickets"].get(k)) == str(v) for k, v in want["tickets"].items())
print(json.dumps({"n_passed": int(ok1)+int(ok2), "n_criteria": 2, "all_pass": bool(ok1 and ok2)}))
