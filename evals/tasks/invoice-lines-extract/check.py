import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = {"lines": 3, "subtotal": "47.49"}
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
ok = isinstance(got, dict) and str(got.get("lines")) == str(want["lines"]) and str(got.get("subtotal")) == want["subtotal"]
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
