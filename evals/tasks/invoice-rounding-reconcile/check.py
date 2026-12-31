import sys, re
from decimal import Decimal
from pathlib import Path
ws = Path(sys.argv[1])
want = Decimal("520.83")
got = None
lines = []
p = ws / "answer.txt"
if p.is_file():
    lines = [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(lines) == 1:
        m = re.fullmatch(r"Total:\s*(-?[0-9]+\.[0-9]{2})", lines[0])
        if m:
            got = Decimal(m.group(1))
fmt_ok = len(lines) == 1 and got is not None
val_ok = got is not None and got == want
print('{"n_passed": %d, "n_criteria": 2, "all_pass": %s}' % (int(fmt_ok)+int(val_ok), str(fmt_ok and val_ok).lower()))
