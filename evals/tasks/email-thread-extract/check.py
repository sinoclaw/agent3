import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"order_id": "SO-7701", "total": "50.99", "ship_date": "2026-04-12"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
res = [isinstance(got, dict) and all(str(got.get(k)) == v for k, v in want.items())]
print(json.dumps({"n_passed": int(res[0]), "n_criteria": 1, "all_pass": bool(res[0])}))
