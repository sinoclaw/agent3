import json, re, sys
from decimal import Decimal
from pathlib import Path

ws = Path(sys.argv[1])
want = Decimal("270.00")
got = None
p = ws / "answer.txt"
if p.is_file():
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*Allowance\s*=\s*(-?[0-9]+(?:\.[0-9]+)?)\s*$", line)
        if m:
            got = Decimal(m.group(1))
ok = got is not None and got == want
print(json.dumps({"n_passed": int(ok), "n_criteria": 1, "all_pass": ok}))
