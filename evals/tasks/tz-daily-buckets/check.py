import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"2026-03-01": {"count": 3, "errors": 1}, "2026-03-02": {"count": 3, "errors": 1}, "2026-03-03": {"count": 2, "errors": 1}, "2026-03-04": {"count": 2, "errors": 1}}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and got == want
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
