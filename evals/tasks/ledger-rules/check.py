import sys, re
from decimal import Decimal
from pathlib import Path
ws = Path(sys.argv[1])
want = Decimal("109.50")
got = None
p = ws / "answer.txt"
if p.is_file():
    for line in p.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*Total:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*$", line)
        if m:
            got = Decimal(m.group(1))
ok = got is not None and got == want
print('{"n_passed": %d, "n_criteria": 1, "all_pass": %s}' % (int(ok), str(ok).lower()))
