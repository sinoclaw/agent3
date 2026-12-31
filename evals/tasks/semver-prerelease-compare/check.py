import sys, importlib.util, json
from pathlib import Path
ws = Path(sys.argv[1])
res = []
try:
    spec = importlib.util.spec_from_file_location("version", str(ws / "app" / "version.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    f = mod.compare_versions
    res.append(f("1.2.3", "1.2.3") == 0 and f("2.0.0", "10.0.0") == -1)
    res.append(f("1.0.0-alpha", "1.0.0") == -1 and f("1.0.0", "1.0.0-alpha") == 1)
    res.append(f("1.0.0-alpha.1", "1.0.0-alpha.beta") == -1 and f("1.0.0-alpha.1", "1.0.0-alpha.2") == -1)
    res.append(f("1.0.0-beta.11", "1.0.0-beta.2") == 1 and f("1.0.0-rc.1", "1.0.0-beta.11") == 1)
    res.append(f("1.0.0+build.5", "1.0.0+build.9") == 0 and f("1.0.0-alpha", "1.0.0-alpha") == 0)
    bad = 0
    for x in ("1.2", "01.2.3", "1.2.3-", "1.2.3-a..b", "1.2.3+", "1.2.3-01"):
        try:
            f(x, "1.2.3")
        except ValueError:
            bad += 1
    res.append(bad == 6)
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 6, "all_pass": len(res)==6 and all(res)}))
