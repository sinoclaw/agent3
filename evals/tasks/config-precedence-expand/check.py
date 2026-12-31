import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = json.loads(r'''{"host": "0.0.0.0", "port": 9100, "debug": true, "retention_days": 14, "api_url": "http://api.internal:9000/v1/${MISSING_PATH}", "timeout": 30}''')
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and set(got.keys()) == set(want.keys()) and all(got.get(k) == v and type(got.get(k)) is type(v) for k, v in want.items())
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
