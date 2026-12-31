import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"requests": 10, "count_5xx": 3, "unique_clients": 5, "top_path": "/api/orders", "top_path_count": 6}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
res = isinstance(got, dict) and all(str(got.get(k)) == str(v) for k, v in want.items())
print(json.dumps({"n_passed": int(res), "n_criteria": 1, "all_pass": bool(res)}))
