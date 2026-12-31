import sys, json
from pathlib import Path
ws = Path(sys.argv[1])
want = json.loads("{\"revenue\": \"1435.00\", \"cogs\": \"598.00\", \"spoilage\": \"117.00\", \"ending_units\": 0, \"ending_value\": \"0.00\", \"unmet_units\": 21}")
got = None
p = ws / "answer.txt"
if p.is_file():
    try: got = json.loads(p.read_text(encoding="utf-8"))
    except Exception: got = None
keys = list(want.keys())
res = [isinstance(got, dict) and str(got.get(k)) == str(want[k]) for k in keys]
print(json.dumps({"n_passed": sum(bool(x) for x in res), "n_criteria": len(res), "all_pass": all(res)}))
