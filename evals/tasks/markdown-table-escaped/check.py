import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
p = ws / "answer.txt"
got = p.read_text(encoding="utf-8").strip() if p.is_file() else ""
ok = got == "5"
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": bool(ok)}))
