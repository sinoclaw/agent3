import sys, importlib.util, json
from pathlib import Path
ws = Path(sys.argv[1])
res = []
try:
    spec = importlib.util.spec_from_file_location("parser", str(ws / "app" / "parser.py"))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    f = mod.parse_record
    res.append(f("a=1; b = two words ;c=x=y") == {"a": "1", "b": "two words", "c": "x=y"})
    res.append(f('a="x;y;z"; b="say \"hi\""; c="p\\q"') == {"a": "x;y;z", "b": 'say "hi"', "c": "p\\q"})
    res.append(f("  ") == {})
    dup = False
    try:
        f("k=1; k=2")
    except ValueError as e:
        dup = "duplicate key" in str(e)
    res.append(dup)
    bad = 0
    for t in ("novalue", "=x", "k=", 'k="open'):
        try:
            f(t)
        except ValueError:
            bad += 1
    res.append(bad == 4)
except Exception as e:
    print("ERR", e)
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": 5, "all_pass": len(res)==5 and all(res)}))
