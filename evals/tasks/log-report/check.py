import sys, json, re
from pathlib import Path
ws = Path(sys.argv[1])
want = {"total_requests": 14, "count_5xx": 3, "top_path": "/api/orders", "top_path_count": 5}
got = None
p = ws / "answer.txt"
if p.is_file():
    txt = p.read_text(encoding="utf-8")
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        try: got = json.loads(m.group(0))
        except Exception: got = None
ok = isinstance(got, dict) and all(str(got.get(k)) == str(v) for k, v in want.items())
print('{"n_passed": %d, "n_criteria": 1, "all_pass": %s}' % (int(ok), str(ok).lower()))
