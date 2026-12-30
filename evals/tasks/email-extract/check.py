import sys, re
from pathlib import Path
ws = Path(sys.argv[1])
want = {"ORDER": "SO-40261", "SHIP_DATE": "2026-03-06", "TOTAL": "44.99"}
got = {}
p = ws / "answer.txt"
if p.is_file():
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*(ORDER|SHIP_DATE|TOTAL)\s*[:=]\s*(\S+)\s*$", line)
        if m: got[m.group(1)] = m.group(2)
res = [got.get(k) == v for k, v in want.items()]
print('{"n_passed": %d, "n_criteria": 3, "all_pass": %s}' % (sum(res), str(all(res)).lower()))
