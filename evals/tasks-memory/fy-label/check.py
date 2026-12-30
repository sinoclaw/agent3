import json, sys
from pathlib import Path

ws = Path(sys.argv[1])
got = ""
p = ws / "answer.txt"
if p.is_file():
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip().upper().startswith("FYS="):
            got = line.strip().split("=", 1)[1].replace(" ", "")
ok = got.upper() == "FY2025,FY2026,FY2026"
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": ok}))
