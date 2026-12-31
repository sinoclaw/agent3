import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = ['allow', 'allow', 'ask', 'deny', 'ask', 'deny', 'ask', 'allow', 'deny', 'ask', 'allow', 'ask', 'ask']
p = ws / "answer.txt"
got = []
if p.is_file():
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if ":" in line:
            a, b = line.split(":", 1)
            if a.strip().isdigit():
                got.append((int(a.strip()), b.strip()))
got.sort()
ok = [d for _, d in got] == want and [i for i, _ in got] == list(range(1, len(want)+1))
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
