import sys, importlib.util
from pathlib import Path
ws = Path(sys.argv[1])
res = []
try:
    spec = importlib.util.spec_from_file_location("intervals", str(ws / "app" / "intervals.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    f = mod.merge_intervals
    res.append(f([[3, 5], [1, 3]]) == [[1, 5]])
    res.append(f([[-2, 0], [0, 2], [5, 6]]) == [[-2, 2], [5, 6]])
    res.append(f([[1, 2], [4, 5], [2, 3]]) == [[1, 3], [4, 5]])
except Exception as e:
    print('ERR', e)
print('{"n_passed": %d, "n_criteria": 3, "all_pass": %s}' % (sum(bool(x) for x in res), str(len(res)==3 and all(res)).lower()))
