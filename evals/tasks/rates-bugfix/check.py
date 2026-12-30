import sys, importlib.util
from decimal import Decimal
from pathlib import Path
ws = Path(sys.argv[1])
res = []
try:
    spec = importlib.util.spec_from_file_location("rates", str(ws / "app" / "rates.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    f = mod.apply_discount
    def eq(a, b):
        return len(a) == len(b) and all(Decimal(str(x)) == Decimal(str(y)) for x, y in zip(a, b))
    res.append(eq(f([10.05, 20.15], 10), [9.05, 18.14]))
    res.append(eq(f([5.0, 7.25], 0), [5.0, 7.25]))
    res.append(eq(f([99.99, 0.05], 100), [0.00, 0.00]))
except Exception as e:
    print('ERR', e)
print('{"n_passed": %d, "n_criteria": 3, "all_pass": %s}' % (sum(bool(x) for x in res), str(len(res)==3 and all(res)).lower()))
