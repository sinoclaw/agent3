import sys, importlib.util, json
from pathlib import Path
ws = Path(sys.argv[1])
res = []
try:
    spec = importlib.util.spec_from_file_location("intervals", str(ws / "app" / "intervals.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    f = mod.merge_intervals; cl = mod.covered_length
    orig = [[5, 1], [3, 5], [1, 3], [10, 12], [12, 12]]
    snapshot = [list(x) for x in orig]
    res.append(f(orig) == [[1, 5], [10, 12]])
    res.append(f([]) == [] and cl([]) == 0)
    res.append(orig == snapshot)
    res.append(cl([[0, 2], [2, 4], [9, 10]]) == 5)
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 4, "all_pass": len(res)==4 and all(res)}))
